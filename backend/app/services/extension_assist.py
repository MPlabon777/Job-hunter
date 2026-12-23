"""What the extension's panel offers beside filling: how well the job fits, saving answers
the user gives in the panel, and drafts for open questions.

Nothing here invents anything. The match is the Filtering agent's own; a skill is added only
when the user says they have it; an answer is saved only when the user gives it; a draft
quotes verified resume facts and is only ever shown to the user to edit.
"""

import re
import uuid
from datetime import UTC, datetime

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.common.profile import CandidateProfile, load_profile
from app.agents.filtering import agent as filtering_agent
from app.agents.research.agent import legitimacy_flags
from app.answers.catalog import ALWAYS_ASK
from app.core.errors import NotFoundError, ValidationFailed
from app.core.ids import uuid7
from app.db.enums import FactKind, FactStatus, MatchCategory, UserJobStateValue
from app.db.models import Company, JobMatch, JobPosting, JobSource, ProfileFact, UserJobState
from app.llm.provider import LLMProvider
from app.schemas.extension import MatchOut
from app.services import facts as facts_service
from app.services.matching import EQUIVALENTS
from app.sources.normalize import extract_skills

ADDED_SKILLS = "Additional skills"  # the resume line for skills confirmed in the panel

# Tools and techniques postings name that the scoring taxonomy does not know. They are shown
# as keywords in the panel and never change the score, so autopilot decisions stay the same.
KEYWORDS: dict[str, str] = {
    "Kafka": r"kafka", "RabbitMQ": r"rabbitmq", "MongoDB": r"mongo ?db", "Redis": r"redis",
    "Snowflake": r"snowflake", "Databricks": r"databricks", "Azure": r"azure",
    "GCP": r"gcp|google cloud", "Terraform": r"terraform", "Ansible": r"ansible",
    "Datadog": r"datadog", "Splunk": r"splunk", "New Relic": r"new relic",
    "BrowserStack": r"browserstack", "Sauce Labs": r"sauce ?labs", "Robot Framework":
    r"robot framework", "SoapUI": r"soap ?ui", "Karate": r"karate (dsl|framework)",
    "Puppeteer": r"puppeteer", "Espresso": r"espresso (test|framework)", "XCUITest": r"xcuitest",
    "TestRail": r"testrail", "Zephyr": r"zephyr", "Xray": r"\bxray (test|for jira)|jira xray",
    "Azure DevOps": r"azure devops", "CircleCI": r"circle ?ci", "Allure": r"allure",
    "React": r"react(\.?js)?", "Node.js": r"node\.?js", "Kotlin": r"kotlin",
    "Microservices": r"micro-?services?", "gRPC": r"grpc", "Contract Testing":
    r"contract test(s|ing)|pact", "Security Testing": r"security testing|penetration testing|owasp",
    "Visual Testing": r"visual (regression )?test(s|ing)|applitools",
    "Regression Testing": r"regression test(s|ing)", "Test Planning": r"test plan(s|ning)?",
}
_KEYWORDS = {name: re.compile(rf"(?<![\w-])(?:{p})(?![\w-])", re.I) for name, p in KEYWORDS.items()}


def extra_keywords(job: JobPosting, profile: CandidateProfile) -> tuple[list[str], list[str]]:
    """Keywords outside the scoring taxonomy: (shown in the profile, not shown)."""
    have = " ; ".join(profile.fact_texts.values())
    asked = [k for k, p in _KEYWORDS.items() if p.search(job.description_text or "")]
    return ([k for k in asked if _KEYWORDS[k].search(have)],
            [k for k in asked if not _KEYWORDS[k].search(have)])


async def _latest_match(session: AsyncSession, user_id: uuid.UUID,
                        job_id: uuid.UUID) -> JobMatch | None:
    return await session.scalar(
        select(JobMatch).where(JobMatch.user_id == user_id, JobMatch.job_posting_id == job_id)
        .order_by(JobMatch.created_at.desc()).execution_options(populate_existing=True))


async def match(session: AsyncSession, user_id: uuid.UUID, job_id: uuid.UUID,
                llm: LLMProvider, *, refresh: bool = False) -> MatchOut:
    """The job's match for this user: the stored one (so the panel and the dashboard agree),
    or a rule-based one when the job has not been scored yet. No LLM call unless the stored
    score had one and is being refreshed, so opening a page costs nothing."""
    row = (await session.execute(
        select(JobPosting, JobSource.kind).join(JobSource, JobSource.id == JobPosting.source_id)
        .where(JobPosting.id == job_id))).first()
    if row is None:
        raise NotFoundError("Job not found")
    job, source_kind = row
    stored = await _latest_match(session, user_id, job_id)
    if stored is None or refresh:
        await filtering_agent.run(session, filtering_agent.FilteringInput(
            user_id=user_id, job_ids=[job_id],
            use_llm=stored is not None and stored.model is not None), llm)
        await session.flush()
        stored = await _latest_match(session, user_id, job_id)
    assert stored is not None
    detail = stored.explanation
    matched = [m.removeprefix("Skill: ") for m in detail.get("confirmed_matches", [])
               if m.startswith("Skill: ")]
    flags = [f for f in legitimacy_flags(job, source_kind, datetime.now(UTC))
             if f != "Very short description"]
    shown, not_shown = extra_keywords(job, await load_profile(session, user_id))
    state = await session.get(UserJobState, (user_id, job_id))
    return MatchOut(
        job_id=job_id, score=stored.score, category=MatchCategory(stored.category),
        matched=matched + shown,
        missing=list(detail.get("not_evidenced_in_profile", [])) + not_shown,
        disqualifiers=list(stored.rejection_reasons), warnings=flags,
        saved=state is not None and state.state == UserJobStateValue.SHORTLISTED)


async def add_skill(session: AsyncSession, user_id: uuid.UUID, job_id: uuid.UUID,
                    skill: str) -> None:
    """Record a skill the posting asks for and the user says they have, as a verified fact."""
    job = await session.get(JobPosting, job_id)
    if job is None:
        raise NotFoundError("Job not found")
    profile = await load_profile(session, user_id)
    shown, not_shown = extra_keywords(job, profile)
    if skill not in {*job.required_skills, *shown, *not_shown}:
        raise ValidationFailed("That skill is not one this job asks for")
    if skill in profile.skills or skill in shown:
        return
    fact = ProfileFact(id=uuid7(), user_id=user_id, kind=FactKind.SKILL,
                       payload={"category": ADDED_SKILLS, "items": [skill]},
                       source_span="Confirmed by the user in the browser extension")
    facts_service.mark(fact, FactStatus.VERIFIED)  # the user is the source
    session.add(fact)
    await session.flush()


async def save_job(session: AsyncSession, user_id: uuid.UUID, job_id: uuid.UUID) -> None:
    state = await session.get(UserJobState, (user_id, job_id))
    if state is None:
        raise NotFoundError("Job not found")
    state.state = UserJobStateValue.SHORTLISTED


# ---- drafts for open questions --------------------------------------------------------------

class Draft(BaseModel):
    text: str | None
    reason: str | None = None


# Words every such question uses; they say nothing about which experience fits.
_COMMON = frozenset(
    "about achieve and any are briefly can company could describe did during example examples "
    "experience experienced explain for from give handled have how into its job most our please "
    "project projects provide role share some specific such team tell that the their them this "
    "time us used using was were what when where which who why will with work worked working "
    "would years you your".split())


def _terms(text: str) -> set[str]:
    return {re.sub(r"(ing|ed|es|s)$", "", w) for w in re.findall(r"[a-z][a-z+#]{2,}", text.lower())
            if w not in _COMMON}


async def draft_answer(session: AsyncSession, user_id: uuid.UUID, question: str,
                       max_length: int | None = None) -> Draft:
    """The verified resume lines that speak to this question, quoted as they are, or nothing
    when none does. A starting point for the user to edit, never filled in by itself."""
    if ALWAYS_ASK.search(question):
        return Draft(text=None, reason="Only you can answer this one")
    profile = await load_profile(session, user_id)
    asked_skills = set(extract_skills(question))
    asked = _terms(question)

    def score(text: str) -> float:
        skills = set(extract_skills(text))
        related = sum(1 for s in asked_skills if EQUIVALENTS.get(s, set()) & skills)
        return 3 * len(asked_skills & skills) + 2 * related + len(asked & _terms(text))

    ranked = sorted(((score(b.text), b.text) for b in profile.bullets),
                    key=lambda x: x[0], reverse=True)
    # One shared everyday word is a coincidence, not an answer.
    lines = [text.strip().rstrip(".") + "." for s, text in ranked if s >= 2][:2]
    if not lines:
        return Draft(text=None, reason="Nothing in your verified resume answers this. "
                                       "Write it yourself and it will be remembered.")
    if max_length:
        while lines and len(" ".join(lines)) > max_length:
            lines.pop()
        if not lines:
            return Draft(text=None, reason="The answer box is too short for a resume example")
    return Draft(text=" ".join(lines))


async def company_of(session: AsyncSession, job_id: uuid.UUID | None) -> str | None:
    if job_id is None:
        return None
    return await session.scalar(select(Company.name).join(
        JobPosting, JobPosting.company_id == Company.id).where(JobPosting.id == job_id))
