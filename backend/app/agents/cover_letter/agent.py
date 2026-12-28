"""Cover Letter Generation agent.

Default path is deterministic: a short letter assembled from the job's own words and the
user's most relevant verified bullets. With an LLM, a draft is generated from the same
material and checked by the truthfulness validator; a failing draft falls back to the
deterministic letter. Company statements are limited to what the posting says.
"""

import re
import uuid

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.base import agent_run
from app.agents.common.profile import CandidateProfile, load_profile
from app.agents.resume.agent import _relevance
from app.core.ids import uuid7
from app.db.enums import DocumentStatus
from app.db.models import Company, CoverLetter, JobPosting, UserPreferences
from app.documents.render import contact_line, render_letter_docx
from app.documents.validator import check_against_sources
from app.llm.provider import LLMProvider, LLMUnavailable
from app.services.matching import EQUIVALENTS
from app.services.storage import Storage

PROMPT_VERSION = "cover-v1"


# What each tone means, for the model, and the fixed phrases of the rule-based letter.
TONES: dict[str, dict[str, str]] = {
    "informal": {
        "guide": "informal: warm and conversational, contractions welcome, still professional",
        "greeting": "Hi {to},", "to": "Hiring Team", "opening": "I'd love to join as your",
        "examples": "A few things I've done recently:",
        "closing": "I'd love to talk about how I can help {company}. Thanks for reading!",
        "sign_off": "Best,"},
    "neutral": {
        "guide": "neutral: plain, confident and professional",
        "greeting": "Dear {to},", "to": "Hiring Team", "opening": "I am applying for the",
        "examples": "A few examples from my recent work:",
        "closing": "I would welcome the chance to bring this experience to {company}. Thank "
                   "you for your time and consideration.",
        "sign_off": "Sincerely,"},
    "formal": {
        "guide": "formal: courteous and traditional, no contractions",
        "greeting": "Dear {to},", "to": "Hiring Committee",
        "opening": "I am writing to express my interest in the",
        "examples": "The following examples illustrate my recent work:",
        "closing": "I would be grateful for the opportunity to discuss my application with "
                   "{company}. Thank you for your consideration.",
        "sign_off": "Yours faithfully,"},
}


class CoverLetterInput(BaseModel):
    user_id: uuid.UUID
    job_id: uuid.UUID
    tone: str | None = None  # None: the tone in the user's preferences
    max_words: int = Field(default=300, ge=120, le=600)
    use_llm: bool = True


class CoverLetterOutput(BaseModel):
    cover_letter_id: uuid.UUID
    used_llm: bool
    fact_ids: list[uuid.UUID]
    validation_issues: list[str] = Field(default_factory=list)


class _Letter(BaseModel):
    body: str
    fact_ids_used: list[str]


def _top_bullets(profile: CandidateProfile, job: JobPosting, n: int = 3) -> list:  # type: ignore[type-arg]
    skills = set(job.required_skills)
    words = set(re.findall(r"[a-z]{5,}", (job.description_text or "").lower()))
    return sorted(profile.bullets, key=lambda b: _relevance(b.text, skills, words),
                  reverse=True)[:n]


def deterministic_letter(profile: CandidateProfile, job: JobPosting,
                         company: str | None, tone: str = "neutral") -> str:
    words = TONES.get(tone, TONES["neutral"])
    have = set(profile.skills)
    matched = [s for s in job.required_skills
               if s in have or EQUIVALENTS.get(s, set()) & have][:6]
    bullets = _top_bullets(profile, job)
    lines = [words["greeting"].format(to=f"{company} {words['to']}" if company
                                      else words["to"]),
             f"{words['opening']} {job.title}"
             + (". " if tone == "informal" else " role. ")
             + (f"My background in {', '.join(matched[:-1])} and {matched[-1]} matches what "
                "the posting asks for." if len(matched) > 1 else
                f"My experience with {matched[0]} matches what the posting asks for."
                if matched else "My experience lines up with the work this role describes.")]
    if bullets:
        lines.append(words["examples"] + "\n"
                     + "\n".join(f"- {b.text}" for b in bullets))
    lines.append(words["closing"].format(company=company or "your team"))
    lines.append(f"{words['sign_off']}\n{profile.name or ''}".strip())
    return "\n\n".join(lines)


async def run(
    session: AsyncSession, inp: CoverLetterInput, llm: LLMProvider, storage: Storage
) -> CoverLetterOutput:
    job = await session.get(JobPosting, inp.job_id)
    if job is None:
        raise LookupError("Job not found")
    company_row = await session.get(Company, job.company_id) if job.company_id else None
    company = company_row.name if company_row else None
    profile = await load_profile(session, inp.user_id)
    if not profile.bullets:
        raise ValueError("Verify your resume facts before generating a cover letter")
    bullets = _top_bullets(profile, job, 5)
    prefs = await session.get(UserPreferences, inp.user_id)
    tone = inp.tone or (prefs.cover_letter_tone if prefs else "neutral")
    text = deterministic_letter(profile, job, company, tone)
    fact_ids = [b.id for b in _top_bullets(profile, job)]
    out = CoverLetterOutput(cover_letter_id=uuid7(), used_llm=False, fact_ids=fact_ids)
    model = None
    async with agent_run(session, inp.user_id, "cover_letter") as rec:
        if inp.use_llm:
            try:
                material = "\n".join(f"[{b.id}] {b.text}" for b in bullets)
                result = await llm.structured(
                    system=("Write a concise, specific cover letter in the given tone. Use only "
                            "the candidate facts and the posting. Do not state facts about the "
                            "company beyond the posting. No numbers, tools or years that the "
                            "facts do not contain."),
                    user=(f"TONE: {TONES[tone]['guide'] if tone in TONES else tone}\n"
                          f"MAX WORDS: {inp.max_words}\n"
                          f"COMPANY: {company or 'not stated'}\n"
                          f"ROLE: {job.title}\nPOSTING:\n{(job.description_text or '')[:5000]}\n"
                          f"\nCANDIDATE NAME: {profile.name}\nFACTS:\n{material}"),
                    schema=_Letter,
                )
                rec.usage(result.tokens_in, result.tokens_out)
                cited = [uuid.UUID(f) for f in result.value.fact_ids_used
                         if _is_uuid(f) and uuid.UUID(f) in profile.fact_texts]
                # Only the cited facts back the candidate's claims. The posting may be
                # quoted for names (company, role, product) but never proves a skill, a
                # number or years the candidate has.
                sources = [profile.fact_texts[f] for f in cited]
                report = check_against_sources(
                    result.value.body, sources, allowed_skills=set(profile.skills),
                    # Names from the whole verified profile (past employers, schools) are
                    # true of the candidate; numbers, skills and scope still need the
                    # cited facts.
                    allowed_terms=[company or "", job.title, profile.name or "",
                                   job.description_text or "",
                                   *profile.fact_texts.values()],
                    max_years=profile.years_experience)
                too_long = len(result.value.body.split()) > inp.max_words * 1.15
                if report.ok and not too_long and cited:
                    text, out.used_llm, out.fact_ids = result.value.body, True, cited
                    model = getattr(llm, "model", llm.name)
                else:
                    out.validation_issues = [i.detail for i in report.issues] + (
                        ["Letter exceeded the word limit"] if too_long else []) + (
                        ["Letter cited no verified facts"] if not cited else [])
                    rec.log("LLM letter failed validation; using the rule-based letter",
                            level="warning", issues=out.validation_issues)
            except LLMUnavailable as exc:
                rec.log("LLM unavailable; using the rule-based letter", level="warning",
                        reason=str(exc)[:200])
        key = f"users/{inp.user_id}/generated/cover-letter-{out.cover_letter_id}.docx"
        await storage.put(key, render_letter_docx(
            text, profile.name, contact_line(profile.location, profile.phone,
                                             profile.contact_email, profile.linkedin_url,
                                             profile.portfolio_url)),
                          "application/vnd.openxmlformats-officedocument."
                          "wordprocessingml.document")
        session.add(CoverLetter(id=out.cover_letter_id, user_id=inp.user_id,
                                job_posting_id=job.id, content=text, storage_key=key,
                                fact_ids=out.fact_ids, tone=tone, model=model,
                                prompt_version=PROMPT_VERSION, status=DocumentStatus.DRAFT))
        rec.log(f"Drafted cover letter for {job.title} ({'AI' if out.used_llm else 'rule-based'})")
    return out


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True
