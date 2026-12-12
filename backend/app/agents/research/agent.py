"""Job Analysis and Research agent.

Extracts requirements and responsibilities, compares them with verified facts, checks for
legitimacy warning signs, and identifies the official application destination. Company facts
come only from the posting and the employer's own job board; nothing is inferred.
"""

import re
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.base import agent_run
from app.agents.common.profile import load_profile
from app.core.ids import uuid7
from app.db.models import Company, JobAnalysis, JobPosting, JobSource
from app.llm.provider import LLMProvider, LLMUnavailable
from app.services.matching import EQUIVALENTS

SECTION = re.compile(
    r"^(?P<h>(what you(?:'ll| will)? (do|bring|need)|responsibilities|requirements|"
    r"qualifications|"
    r"minimum qualifications|preferred qualifications|nice to have|about you|you have|"
    r"what we('re| are) looking for|bonus points|the role))\s*:?\s*$",
    re.I | re.M,
)
SCAM_SIGNS = [
    (re.compile(r"\b(pay|purchase|buy)\b.{0,30}\b(equipment|training|starter kit|fee)\b", re.I),
     "Asks the candidate to pay for something"),
    (re.compile(r"\b(telegram|whatsapp|signal)\b.{0,40}\b(interview|contact|message)\b", re.I),
     "Interview or contact through a chat app"),
    (re.compile(r"\b(wire transfer|gift cards?|cryptocurrency payment)\b", re.I),
     "Mentions unusual payment methods"),
    (re.compile(r"\bssn\b|social security number", re.I), "Asks for a Social Security number"),
]
OFFICIAL_ATS_HOSTS = ("greenhouse.io", "lever.co", "myworkdayjobs.com", "ashbyhq.com",
                      "icims.com", "smartrecruiters.com")


class ResearchInput(BaseModel):
    user_id: uuid.UUID
    job_id: uuid.UUID
    use_llm: bool = True


class ResearchOutput(BaseModel):
    analysis_id: uuid.UUID
    summary: str
    required: list[str]
    preferred: list[str]
    responsibilities: list[str]
    matched: list[str]
    missing: list[str]
    legitimacy_flags: list[str]
    official_apply_url: str | None
    ats_type: str | None


class _LLMSummary(BaseModel):
    plain_summary: str = Field(description="Two or three sentences, plain language")
    required: list[str]
    preferred: list[str]
    responsibilities: list[str]


def split_sections(text: str) -> dict[str, list[str]]:
    """Group bullet-ish lines under the nearest recognizable heading."""
    sections: dict[str, list[str]] = {"responsibilities": [], "required": [], "preferred": [],
                                      "other": []}
    current = "other"
    for raw in text.splitlines():
        line = raw.strip(" -•*\t")
        if not line:
            continue
        heading = SECTION.match(line)
        if heading:
            h = heading.group("h").lower()
            if "prefer" in h or "nice" in h or "bonus" in h:
                current = "preferred"
            elif h.endswith(" do") or "responsibil" in h or "the role" in h:
                current = "responsibilities"
            else:
                current = "required"
            continue
        if len(line) < 200:
            sections[current].append(line)
    if not sections["required"] and not sections["responsibilities"]:
        sections["required"] = [ln for ln in sections["other"] if re.search(
            r"\b(experience|years|knowledge|proficien|familiar|skills?)\b", ln, re.I)]
    return sections


def legitimacy_flags(job: JobPosting, source_kind: str, now: datetime) -> list[str]:
    flags: list[str] = []
    text = job.description_text or ""
    for pattern, message in SCAM_SIGNS:
        if pattern.search(text):
            flags.append(message)
    if len(text) < 200:
        flags.append("Very short description")
    if job.posted_at and now - job.posted_at > timedelta(days=45):
        flags.append("Posted more than 45 days ago; may be stale")
    if job.status == "closed":
        flags.append("No longer listed on the employer's board")
    if source_kind == "adzuna" and not job.apply_url:
        flags.append("Official application page not yet confirmed (aggregator listing)")
    if job.salary_min and job.salary_max and job.salary_max > job.salary_min * 3:
        flags.append("Unusually wide salary range")
    return flags


def official_destination(job: JobPosting, company: Company | None) -> tuple[str | None, str | None]:
    url = job.apply_url
    if not url:
        return None, None
    host = urlparse(url).hostname or ""
    for ats in OFFICIAL_ATS_HOSTS:
        if host.endswith(ats):
            return url, ats.split(".")[0].replace("myworkdayjobs", "workday")
    if company and company.domain and host.endswith(company.domain):
        return url, None
    if host in ("localhost", "mock-ats.test") or host.startswith("mock"):
        return url, "mock"
    return url, None


async def run(session: AsyncSession, inp: ResearchInput, llm: LLMProvider) -> ResearchOutput:
    row = (await session.execute(
        select(JobPosting, Company, JobSource.kind)
        .outerjoin(Company, Company.id == JobPosting.company_id)
        .join(JobSource, JobSource.id == JobPosting.source_id)
        .where(JobPosting.id == inp.job_id)
    )).first()
    if row is None:
        raise LookupError("Job not found")
    job, company, source_kind = row
    profile = await load_profile(session, inp.user_id)
    text = job.description_text or ""
    sections = split_sections(text)
    summary = (f"{job.title} at {company.name if company else 'an unnamed company'}"
               f"{', ' + job.location if job.location else ''}.")
    model = None
    async with agent_run(session, inp.user_id, "research") as rec:
        if inp.use_llm and text:
            try:
                out = await llm.structured(
                    system="Summarize the job posting. Use only what the posting says.",
                    user=text[:8000], schema=_LLMSummary)
                summary = out.value.plain_summary
                sections["required"] = out.value.required or sections["required"]
                sections["preferred"] = out.value.preferred or sections["preferred"]
                sections["responsibilities"] = (out.value.responsibilities
                                                or sections["responsibilities"])
                rec.usage(out.tokens_in, out.tokens_out)
                model = getattr(llm, "model", llm.name)
            except LLMUnavailable as exc:
                rec.log("LLM summary unavailable; using rule-based extraction", level="warning",
                        reason=str(exc)[:200])
        have = set(profile.skills)
        matched, missing = [], []
        for skill in job.required_skills:
            if skill in have or EQUIVALENTS.get(skill, set()) & have:
                matched.append(skill)
            else:
                missing.append(skill)
        flags = legitimacy_flags(job, source_kind, datetime.now(UTC))
        apply_url, ats = official_destination(job, company)
        analysis = JobAnalysis(
            id=uuid7(), user_id=inp.user_id, job_posting_id=job.id, summary=summary,
            requirements={"required": sections["required"], "preferred": sections["preferred"]},
            responsibilities=sections["responsibilities"], matched=matched, missing=missing,
            company_research={
                "name": company.name if company else None,
                "ats": ats,
                "sources": ["job posting", f"{source_kind} feed"],
                "note": "Company facts are limited to the posting and the employer's board.",
            },
            legitimacy_flags=flags, screening_questions=[], evidence_urls=[job.canonical_url],
            model=model,
        )
        session.add(analysis)
        rec.log(f"Analyzed {job.title}: {len(matched)} skills matched, {len(missing)} not "
                f"evidenced, {len(flags)} flags")
    return ResearchOutput(
        analysis_id=analysis.id, summary=summary, required=sections["required"],
        preferred=sections["preferred"], responsibilities=sections["responsibilities"],
        matched=matched, missing=missing, legitimacy_flags=flags,
        official_apply_url=apply_url, ats_type=ats,
    )
