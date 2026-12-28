"""Job Filtering and Qualification agent.

Input: job IDs for one user. Output: a stored JobMatch per job with score and explanation.
Deterministic rules decide; the LLM (when configured) may only contribute skill
equivalences that cite a verified fact, and a responsibilities-alignment judgement.
"""

import uuid

from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.base import agent_run
from app.agents.common.profile import CandidateProfile, load_profile
from app.core.ids import uuid7
from app.db.models import Company, JobMatch, JobPosting, UserPreferences, UserVerifiedAnswer
from app.llm.provider import LLMProvider, LLMUnavailable
from app.services.matching import LLMAssessment, MatchResult, explanation, score_job

LLM_REVIEW_LIMIT = 20


class FilteringInput(BaseModel):
    user_id: uuid.UUID
    job_ids: list[uuid.UUID]
    use_llm: bool = True
    # Only the rules changed: a better score from an earlier LLM review still stands.
    keep_reviewed: bool = False


class FilteringOutput(BaseModel):
    scored: int
    rejected: int
    llm_reviewed: int
    results: dict[str, int | None] = Field(default_factory=dict)  # job id -> score


class _LLMEquivalence(BaseModel):
    required_skill: str
    fact_id: str = Field(description="ID of the verified fact that demonstrates the skill")
    reason: str


class _LLMReview(BaseModel):
    equivalences: list[_LLMEquivalence]
    responsibilities_alignment: float = Field(ge=0, le=1)
    responsibilities_reason: str


SYSTEM = (
    "You assess how a candidate's VERIFIED experience fits a job. Use only the facts given. "
    "Claim an equivalence only when a listed fact clearly demonstrates the required skill or "
    "an equivalent one, and cite that fact's id. Never invent experience. If unsure, omit it."
)


async def _needs_sponsorship(session: AsyncSession, user_id: uuid.UUID) -> bool | None:
    answer = await session.scalar(
        select(UserVerifiedAnswer).where(UserVerifiedAnswer.user_id == user_id,
                                         UserVerifiedAnswer.question_key == "requires_sponsorship")
    )
    if answer is None:
        return None
    return answer.answer.strip().lower().startswith("y")


async def _llm_review(
    llm: LLMProvider, job: JobPosting, profile: CandidateProfile, result: MatchResult
) -> tuple[LLMAssessment, int, int]:
    facts = "\n".join(f"[{fid}] {text}" for fid, text in profile.fact_texts.items())[:12000]
    prompt = (
        f"JOB TITLE: {job.title}\nJOB DESCRIPTION:\n{(job.description_text or '')[:6000]}\n\n"
        f"SKILLS NOT YET EVIDENCED: {', '.join(result.not_evidenced) or 'none'}\n\n"
        f"CANDIDATE VERIFIED FACTS:\n{facts}\n\n"
        "Return equivalences only for the skills not yet evidenced, and rate how well the "
        "candidate's past responsibilities align with this role's responsibilities (0 to 1)."
    )
    out = await llm.structured(system=SYSTEM, user=prompt, schema=_LLMReview)
    review = out.value
    assessment = LLMAssessment(
        equivalences={e.required_skill: e.fact_id for e in review.equivalences
                      if e.required_skill in result.not_evidenced},
        responsibilities_alignment=review.responsibilities_alignment,
        responsibilities_reason=review.responsibilities_reason[:300],
    )
    return assessment, out.tokens_in, out.tokens_out


async def run(session: AsyncSession, inp: FilteringInput, llm: LLMProvider) -> FilteringOutput:
    prefs = await session.get(UserPreferences, inp.user_id)
    if prefs is None:
        raise LookupError("Preferences missing")
    profile = await load_profile(session, inp.user_id)
    needs_sponsorship = await _needs_sponsorship(session, inp.user_id)
    rows = (await session.execute(
        select(JobPosting, Company.name).outerjoin(Company, Company.id == JobPosting.company_id)
        .where(JobPosting.id.in_(inp.job_ids))
    )).all()
    out = FilteringOutput(scored=0, rejected=0, llm_reviewed=0)
    async with agent_run(session, inp.user_id, "filtering") as rec:
        for job, company in rows:
            result = score_job(job, company, profile, prefs, needs_sponsorship=needs_sponsorship)
            model = None
            if (inp.use_llm and result.hard_filter_passed and out.llm_reviewed < LLM_REVIEW_LIMIT
                    and profile.fact_texts):
                try:
                    assessment, t_in, t_out = await _llm_review(llm, job, profile, result)
                    result = score_job(job, company, profile, prefs,
                                       needs_sponsorship=needs_sponsorship, llm=assessment)
                    rec.usage(t_in, t_out)
                    out.llm_reviewed += 1
                    model = getattr(llm, "model", llm.name)
                except LLMUnavailable as exc:
                    rec.log("LLM review skipped; deterministic score kept", level="warning",
                            reason=str(exc)[:200])
                    inp.use_llm = False  # don't retry a missing provider for every job
            await _store(session, inp.user_id, job.id, result, model, inp.keep_reviewed)
            out.scored += 1
            out.rejected += int(not result.hard_filter_passed)
            out.results[str(job.id)] = result.score
        rec.log(f"Scored {out.scored} jobs ({out.rejected} rejected by hard rules)",
                llm_reviewed=out.llm_reviewed)
    return out


async def _store(session: AsyncSession, user_id: uuid.UUID, job_id: uuid.UUID,
                 result: MatchResult, model: str | None, keep_reviewed: bool = False) -> None:
    if keep_reviewed and result.hard_filter_passed:
        kept = await session.scalar(
            update(JobMatch).where(JobMatch.user_id == user_id, JobMatch.job_posting_id == job_id,
                                   JobMatch.model.is_not(None), JobMatch.score > result.score)
            .values(hard_filter_passed=True, rejection_reasons=[]).returning(JobMatch.id)
            .execution_options(synchronize_session=False))
        if kept:
            return
    values = dict(
        id=uuid7(), user_id=user_id, job_posting_id=job_id,
        hard_filter_passed=result.hard_filter_passed, rejection_reasons=result.disqualifiers,
        score=result.score, category=result.category.value,
        criteria={k: v.model_dump() for k, v in result.criteria.items()},
        explanation=explanation(result), weights_version=result.weights_version, model=model,
    )
    stmt = insert(JobMatch).values(**values)
    stmt = stmt.on_conflict_do_update(
        constraint="uq_job_matches_user_id",
        set_={k: stmt.excluded[k] for k in ("hard_filter_passed", "rejection_reasons", "score",
                                            "category", "criteria", "explanation", "model")},
    )
    await session.execute(stmt)
