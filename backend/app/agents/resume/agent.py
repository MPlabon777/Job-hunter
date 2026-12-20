"""Resume Optimization agent.

Builds a job-specific resume by selecting, ordering and (optionally) rephrasing VERIFIED facts.
Every line in the output cites the fact IDs it came from. LLM rewrites pass through the
truthfulness validator; a rewrite that adds a number, skill or years claim is discarded and
the original fact text is used instead. The original resume is never modified.
"""

import re
import uuid
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.base import agent_run
from app.agents.common.profile import CandidateProfile, FactRef, load_profile
from app.core.ids import uuid7
from app.db.enums import DocumentStatus
from app.db.models import JobPosting, Resume, ResumeVersion
from app.documents.render import render_resume_docx
from app.documents.validator import check_against_sources
from app.llm.provider import LLMProvider, LLMUnavailable
from app.services.matching import EQUIVALENTS
from app.services.storage import Storage
from app.sources.normalize import extract_skills

PROMPT_VERSION = "resume-v1"
MAX_BULLETS_FIRST_JOB = 8
MAX_BULLETS_OTHER_JOBS = 4
MAX_PROJECTS = 3
# Bullets and projects that name the most skills are the candidate's strongest lines. They
# stay in every version, so a posting that lists few skills (and so matches weaker lines by
# chance wording) cannot push them out.
CORE_BULLETS_FIRST_JOB = 2
CORE_BULLETS_OTHER_JOBS = 1
CORE_PROJECTS = 1


class ResumeInput(BaseModel):
    user_id: uuid.UUID
    job_id: uuid.UUID
    use_llm: bool = True


class ResumeOutput(BaseModel):
    resume_version_id: uuid.UUID
    fact_ids: list[uuid.UUID]
    rewrites_accepted: int
    rewrites_rejected: int
    rejected_reasons: list[str] = Field(default_factory=list)


class _Rewrite(BaseModel):
    fact_id: str
    text: str


class _Rewrites(BaseModel):
    bullets: list[_Rewrite]


SYSTEM = (
    "You tighten resume bullets for a specific job. Rephrase for clarity and to surface "
    "relevant keywords ONLY when the original bullet already supports them. Do not add tools, "
    "numbers, scope, titles or outcomes that the original does not state. Keep each bullet one "
    "sentence. Return the same fact_id for each bullet."
)



def group_skills(facts: list[tuple[Any, str]], job_skills: set[str]) -> list[dict[str, Any]]:
    """Skill facts ("Category: a, b") as resume lines, most job-relevant first. Facts with
    the same category (e.g. several "Tools: ..." lines) become one line; items are not
    duplicated, and every source fact ID is kept for traceability."""
    grouped: dict[str, dict[str, Any]] = {}
    for fact_id, text in facts:
        if ":" not in text:
            continue
        category, items_text = text.split(":", 1)
        group = grouped.setdefault(category.strip().lower(), {
            "category": category.strip(), "items": [], "fact_ids": []})
        for item in (i.strip() for i in items_text.split(",")):
            if item and item.lower() not in {x.lower() for x in group["items"]}:
                group["items"].append(item)
        group["fact_ids"].append(str(fact_id))

    def relevant(item: str) -> int:
        return len(set(extract_skills(item)) & job_skills)

    for group in grouped.values():
        group["items"].sort(key=lambda i: -relevant(i))
    return sorted(grouped.values(), key=lambda g: -sum(relevant(i) for i in g["items"]))

def _relevance(text: str, job_skills: set[str], job_words: set[str]) -> float:
    skills = set(extract_skills(text))
    direct = len(skills & job_skills)
    via = sum(1 for s in job_skills if EQUIVALENTS.get(s, set()) & skills)
    words = set(re.findall(r"[a-z]{5,}", text.lower()))
    return direct * 3 + via * 2 + len(words & job_words) * 0.2


def _strength(text: str) -> int:
    return len(set(extract_skills(text)))


def pick(items: list[FactRef], limit: int, core: int, job_skills: set[str],
         job_words: set[str]) -> list[FactRef]:
    """The `limit` lines to show: the `core` strongest lines always, then the most
    job-relevant. Shown most relevant first, strength breaking ties; earlier lines on the
    original resume win remaining ties."""
    order = {id(item): i for i, item in enumerate(items)}
    strongest = sorted(items, key=lambda b: (-_strength(b.text), order[id(b)]))[:core]
    relevant = sorted(items, key=lambda b: (-_relevance(b.text, job_skills, job_words),
                                            order[id(b)]))
    chosen = list(strongest)
    for item in relevant:
        if len(chosen) >= limit:
            break
        if item not in chosen:
            chosen.append(item)
    return sorted(chosen, key=lambda b: (-(_relevance(b.text, job_skills, job_words)
                                           + 0.5 * _strength(b.text)), order[id(b)]))


def build_content(profile: CandidateProfile, job: JobPosting) -> dict[str, Any]:
    job_skills = set(job.required_skills)
    job_words = set(re.findall(r"[a-z]{5,}", (job.description_text or "").lower()))
    by_parent: dict[uuid.UUID | None, list[FactRef]] = {}
    for b in profile.bullets:
        by_parent.setdefault(b.parent_id, []).append(b)

    def contact(field: str) -> str | None:
        return getattr(profile, field)

    experience = []
    jobs = sorted(profile.jobs, key=lambda j: j.payload.get("start") or "", reverse=True)
    for index, job_fact in enumerate(jobs):
        limit = MAX_BULLETS_FIRST_JOB if index == 0 else MAX_BULLETS_OTHER_JOBS
        core = CORE_BULLETS_FIRST_JOB if index == 0 else CORE_BULLETS_OTHER_JOBS
        bullets = pick(by_parent.get(job_fact.id, []), limit, core, job_skills, job_words)
        experience.append({
            "fact_id": str(job_fact.id),
            "title": job_fact.payload.get("title"), "company": job_fact.payload.get("company"),
            "start": job_fact.payload.get("start"), "end": job_fact.payload.get("end"),
            "current": job_fact.payload.get("current"),
            "bullets": [{"text": b.text, "fact_ids": [str(b.id)]} for b in bullets],
        })

    # Only skill facts: a bullet such as "Led migration: moved tests to Playwright" must
    # never become a skill line called "Led migration".
    skill_groups = group_skills([(fid, profile.fact_texts[fid])
                                 for fid in profile.skill_fact_ids], job_skills)

    project_out = []
    for project in pick(profile.projects, MAX_PROJECTS, CORE_PROJECTS, job_skills, job_words):
        project_out.append({
            "fact_id": str(project.id), "name": project.payload.get("name"),
            "technologies": project.payload.get("technologies", []),
            "bullets": [{"text": b.text, "fact_ids": [str(b.id)]}
                        for b in by_parent.get(project.id, [])[:2]],
        })

    summary_fact = next((fid for fid, t in profile.fact_texts.items()
                         if t == profile.summary), None)
    return {
        "header": {"name": profile.name, "headline": profile.headline,
                   "location": profile.location, "email": contact("contact_email"),
                   "phone": contact("phone"), "linkedin": profile.linkedin_url,
                   "portfolio": profile.portfolio_url},
        "summary": {"text": profile.summary or "",
                    "fact_ids": [str(summary_fact)] if summary_fact else []},
        "skills": skill_groups,
        "experience": experience,
        "projects": project_out,
        "education": [{"fact_id": str(e.id), "degree": e.payload.get("degree"),
                       "institution": e.payload.get("institution"),
                       "details": e.payload.get("details")} for e in profile.education],
        "certifications": [{"fact_id": str(c.id), "text": c.text}
                           for c in profile.certifications],
        "languages": [{"fact_id": str(lang.id), "text": lang.text}
                      for lang in profile.languages],
        "target_job": {"id": str(job.id), "title": job.title},
    }


def _all_fact_ids(content: dict[str, Any]) -> list[uuid.UUID]:
    ids: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "fact_id" and value:
                    ids.append(value)
                elif key == "fact_ids":
                    ids.extend(value)
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(content)
    return [uuid.UUID(i) for i in dict.fromkeys(ids)]


async def _rewrite_bullets(
    llm: LLMProvider, content: dict[str, Any], profile: CandidateProfile, job: JobPosting,
    out: ResumeOutput,
) -> tuple[int, int]:
    bullets = [b for j in content["experience"] for b in j["bullets"]]
    if not bullets:
        return 0, 0
    listing = "\n".join(f"[{b['fact_ids'][0]}] {b['text']}" for b in bullets)
    result = await llm.structured(
        system=SYSTEM,
        user=f"JOB: {job.title}\nKEY SKILLS: {', '.join(job.required_skills)}\n\n"
             f"BULLETS:\n{listing}",
        schema=_Rewrites,
    )
    by_id = {r.fact_id: r.text.strip() for r in result.value.bullets}
    for bullet in bullets:
        fid = bullet["fact_ids"][0]
        candidate = by_id.get(fid)
        if not candidate or candidate == bullet["text"]:
            continue
        report = check_against_sources(candidate, [profile.fact_texts[uuid.UUID(fid)]])
        if report.ok and len(candidate) <= len(bullet["text"]) * 1.4 + 20:
            bullet["original_text"] = bullet["text"]
            bullet["text"] = candidate
            out.rewrites_accepted += 1
        else:
            out.rewrites_rejected += 1
            out.rejected_reasons.extend(i.detail for i in report.issues)
    return result.tokens_in, result.tokens_out


async def run(
    session: AsyncSession, inp: ResumeInput, llm: LLMProvider, storage: Storage
) -> ResumeOutput:
    job = await session.get(JobPosting, inp.job_id)
    if job is None:
        raise LookupError("Job not found")
    profile = await load_profile(session, inp.user_id)
    if not profile.jobs and not profile.bullets:
        raise ValueError("Verify your resume facts before generating a tailored resume")
    base_resume = await session.scalar(
        select(Resume).where(Resume.user_id == inp.user_id, Resume.is_original.is_(True))
        .order_by(Resume.created_at.desc()))
    if base_resume is None:
        raise ValueError("Upload a resume first")
    content = build_content(profile, job)
    out = ResumeOutput(resume_version_id=uuid7(), fact_ids=[], rewrites_accepted=0,
                       rewrites_rejected=0)
    model = None
    async with agent_run(session, inp.user_id, "resume") as rec:
        if inp.use_llm:
            try:
                t_in, t_out = await _rewrite_bullets(llm, content, profile, job, out)
                rec.usage(t_in, t_out)
                model = getattr(llm, "model", llm.name)
            except LLMUnavailable as exc:
                rec.log("LLM rewrite unavailable; using verified wording", level="warning",
                        reason=str(exc)[:200])
        out.fact_ids = _all_fact_ids(content)
        # Final guard: every cited fact must be one of this user's verified facts.
        unknown = [f for f in out.fact_ids if f not in profile.fact_texts]
        if unknown:
            raise ValueError(f"Resume cites unverified facts: {unknown}")
        data = render_resume_docx(content)
        key = f"users/{inp.user_id}/generated/resume-{out.resume_version_id}.docx"
        await storage.put(key, data, "application/vnd.openxmlformats-officedocument."
                                     "wordprocessingml.document")
        session.add(ResumeVersion(
            id=out.resume_version_id, user_id=inp.user_id, resume_id=base_resume.id,
            job_posting_id=job.id, content=content, storage_key=key, fact_ids=out.fact_ids,
            model=model, prompt_version=PROMPT_VERSION, status=DocumentStatus.DRAFT,
        ))
        rec.log(f"Drafted resume for {job.title}: {len(out.fact_ids)} facts, "
                f"{out.rewrites_accepted} rewrites kept, {out.rewrites_rejected} discarded")
    return out
