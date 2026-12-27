import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Query, status
from sqlalchemy import select

from app.api.deps import CurrentUser, SessionDep
from app.core.errors import NotFoundError
from app.core.ids import uuid7
from app.db.enums import FactKind, FactStatus
from app.db.models import ProfileFact, UserProfile, UserVerifiedAnswer
from app.schemas.profile import (
    FactCreate,
    FactOut,
    FactUpdate,
    JobEntryIn,
    ProfileOut,
    ProfileUpdate,
    VerifiedAnswerIn,
    VerifiedAnswerOut,
)
from app.services import audit, resume_score
from app.services import facts as facts_service

router = APIRouter(prefix="/profile", tags=["profile"])


async def _profile(session: SessionDep, user_id: uuid.UUID) -> UserProfile:
    profile = await session.get(UserProfile, user_id)
    if profile is None:
        raise NotFoundError("Profile not found")
    return profile


@router.get("", response_model=ProfileOut)
async def get_profile(user: CurrentUser, session: SessionDep) -> ProfileOut:
    return ProfileOut.model_validate(await _profile(session, user.id))


@router.patch("", response_model=ProfileOut)
async def update_profile(body: ProfileUpdate, user: CurrentUser, session: SessionDep) -> ProfileOut:
    profile = await _profile(session, user.id)
    changes = body.model_dump(exclude_unset=True, mode="json")
    for field, value in changes.items():
        setattr(profile, field, value)
    await audit.record(session, action="profile.update", user_id=user.id,
                       details={"fields": sorted(changes)})
    await session.commit()
    await session.refresh(profile)
    return ProfileOut.model_validate(profile)


@router.get("/facts", response_model=list[FactOut])
async def list_facts(
    user: CurrentUser,
    session: SessionDep,
    kind: Annotated[FactKind | None, Query()] = None,
    status_: Annotated[FactStatus | None, Query(alias="status")] = None,
) -> list[FactOut]:
    query = select(ProfileFact).where(ProfileFact.user_id == user.id)
    if kind:
        query = query.where(ProfileFact.kind == kind)
    if status_:
        query = query.where(ProfileFact.status == status_)
    rows = await session.scalars(query.order_by(ProfileFact.position, ProfileFact.created_at))
    return [FactOut.model_validate(r) for r in rows]


@router.post("/facts", response_model=FactOut, status_code=status.HTTP_201_CREATED)
async def add_fact(body: FactCreate, user: CurrentUser, session: SessionDep) -> FactOut:
    if body.parent_id:
        await facts_service.get_fact(session, user.id, body.parent_id)
    fact = ProfileFact(id=uuid7(), user_id=user.id, kind=body.kind, payload=body.payload,
                       parent_id=body.parent_id, source_span="Entered by the user")
    facts_service.mark(fact, FactStatus.VERIFIED)  # the user is the source
    session.add(fact)
    await audit.record(session, action="fact.create", user_id=user.id, target_type="fact",
                       target_id=fact.id, details={"kind": body.kind.value})
    await session.commit()
    await session.refresh(fact)
    return FactOut.model_validate(fact)


@router.post("/jobs", response_model=list[FactOut], status_code=status.HTTP_201_CREATED)
async def add_job(body: JobEntryIn, user: CurrentUser, session: SessionDep) -> list[FactOut]:
    """Add a past or current job by hand, with its lines, as verified facts."""
    job = ProfileFact(id=uuid7(), user_id=user.id, kind=FactKind.JOB, payload={
        "title": body.title, "company": body.company, "start": body.start, "end": body.end,
        "current": body.end is None})
    lines = [ProfileFact(id=uuid7(), user_id=user.id, kind=FactKind.BULLET, parent_id=job.id,
                         payload={"text": text}, position=i)
             for i, text in enumerate(body.bullets)]
    for fact in (job, *lines):
        fact.source_span = "Entered by the user"
        facts_service.mark(fact, FactStatus.VERIFIED)
        session.add(fact)
        await session.flush()  # the lines point at the job
    await audit.record(session, action="fact.create", user_id=user.id, target_type="fact",
                       target_id=job.id, details={"kind": "job", "lines": len(lines)})
    await session.commit()
    for fact in (job, *lines):
        await session.refresh(fact)
    return [FactOut.model_validate(f) for f in (job, *lines)]


@router.get("/score", response_model=resume_score.ResumeScore)
async def score(user: CurrentUser, session: SessionDep) -> resume_score.ResumeScore:
    """How strong the profile is as a resume, and what would raise it."""
    return await resume_score.resume_score(session, user.id)


@router.patch("/facts/{fact_id}", response_model=FactOut)
async def update_fact(
    fact_id: uuid.UUID, body: FactUpdate, user: CurrentUser, session: SessionDep
) -> FactOut:
    fact = await facts_service.get_fact(session, user.id, fact_id)
    if body.payload is not None:
        fact.payload = body.payload
        fact.source_span = (fact.source_span or "") + "\n[corrected by the user]"
        facts_service.mark(fact, body.status or FactStatus.VERIFIED)
    elif body.status is not None:
        facts_service.mark(fact, body.status)
    await audit.record(session, action="fact.update", user_id=user.id, target_type="fact",
                       target_id=fact.id,
                       details={"status": fact.status.value, "corrected": body.payload is not None})
    await session.commit()
    await session.refresh(fact)
    return FactOut.model_validate(fact)


@router.post("/facts/verify-all", response_model=dict[str, int])
async def verify_all(
    user: CurrentUser,
    session: SessionDep,
    resume_id: Annotated[uuid.UUID | None, Query()] = None,
) -> dict[str, int]:
    """Confirm every extracted fact at once, after the user has reviewed the list."""
    query = select(ProfileFact).where(
        ProfileFact.user_id == user.id, ProfileFact.status == FactStatus.EXTRACTED
    )
    if resume_id:
        query = query.where(ProfileFact.source_resume_id == resume_id)
    rows = list(await session.scalars(query))
    for fact in rows:
        facts_service.mark(fact, FactStatus.VERIFIED)
    await audit.record(session, action="fact.verify_all", user_id=user.id,
                       details={"count": len(rows)})
    await session.commit()
    return {"verified": len(rows)}


@router.get("/answers", response_model=list[VerifiedAnswerOut])
async def list_answers(user: CurrentUser, session: SessionDep) -> list[VerifiedAnswerOut]:
    rows = await session.scalars(
        select(UserVerifiedAnswer)
        .where(UserVerifiedAnswer.user_id == user.id)
        .order_by(UserVerifiedAnswer.question_key)
    )
    return [VerifiedAnswerOut.model_validate(r) for r in rows]


@router.put("/answers", response_model=VerifiedAnswerOut)
async def upsert_answer(
    body: VerifiedAnswerIn, user: CurrentUser, session: SessionDep
) -> VerifiedAnswerOut:
    row = await session.scalar(
        select(UserVerifiedAnswer).where(
            UserVerifiedAnswer.user_id == user.id,
            UserVerifiedAnswer.question_key == body.question_key,
        )
    )
    if row is None:
        row = UserVerifiedAnswer(id=uuid7(), user_id=user.id, question_key=body.question_key)
        session.add(row)
    row.question_text = body.question_text
    row.answer = body.answer
    row.sensitive = body.sensitive
    row.reuse_allowed = body.reuse_allowed
    row.confirmed_at = datetime.now(UTC)
    await audit.record(session, action="answer.upsert", user_id=user.id,
                       target_type="verified_answer", target_id=body.question_key,
                       details={"sensitive": body.sensitive, "reuse_allowed": body.reuse_allowed})
    await session.commit()
    await session.refresh(row)
    return VerifiedAnswerOut.model_validate(row)


@router.delete("/answers/{question_key}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_answer(question_key: str, user: CurrentUser, session: SessionDep) -> None:
    row = await session.scalar(
        select(UserVerifiedAnswer).where(
            UserVerifiedAnswer.user_id == user.id, UserVerifiedAnswer.question_key == question_key
        )
    )
    if row is None:
        raise NotFoundError("Answer not found")
    await session.delete(row)
    await audit.record(session, action="answer.delete", user_id=user.id,
                       target_type="verified_answer", target_id=question_key)
    await session.commit()


