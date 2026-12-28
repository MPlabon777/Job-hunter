"""The interview calendar, preparation for one job's interview, and practice answers."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Response, status
from sqlalchemy import select

from app.agents.interview_prep import agent as prep_agent
from app.api.deps import CurrentUser, LLMDep, SessionDep
from app.core.errors import NotFoundError
from app.db.models import InterviewPrep, JobPosting
from app.schemas.agents import GenerateIn
from app.schemas.interviews import (
    InterviewIn,
    InterviewOut,
    InterviewUpdate,
    PracticeIn,
    PracticeOut,
    PrepOut,
)
from app.services import audit
from app.services import interviews as service

router = APIRouter(tags=["interviews"])


@router.get("/interviews", response_model=list[InterviewOut])
async def list_interviews(user: CurrentUser, session: SessionDep, start: datetime | None = None,
                          end: datetime | None = None) -> list[InterviewOut]:
    return await service.listing(session, user.id, start, end)


@router.post("/interviews", response_model=InterviewOut, status_code=status.HTTP_201_CREATED)
async def book(body: InterviewIn, user: CurrentUser, session: SessionDep) -> InterviewOut:
    interview_id = await service.book(session, user.id, body)
    await audit.record(session, action="interview.create", user_id=user.id,
                       target_type="interview", target_id=interview_id)
    await session.commit()
    return await service.one(session, user.id, interview_id)


@router.patch("/interviews/{interview_id}", response_model=InterviewOut)
async def update(interview_id: uuid.UUID, body: InterviewUpdate, user: CurrentUser,
                 session: SessionDep) -> InterviewOut:
    await service.update(session, user.id, interview_id, body)
    await audit.record(session, action="interview.update", user_id=user.id,
                       target_type="interview", target_id=interview_id)
    await session.commit()
    return await service.one(session, user.id, interview_id)


@router.delete("/interviews/{interview_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove(interview_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> None:
    """Takes it off the calendar. The application keeps its status."""
    await service.remove(session, user.id, interview_id)
    await audit.record(session, action="interview.delete", user_id=user.id,
                       target_type="interview", target_id=interview_id)
    await session.commit()


@router.get("/interviews/{interview_id}/calendar.ics")
async def calendar_file(interview_id: uuid.UUID, user: CurrentUser,
                        session: SessionDep) -> Response:
    text = service.ics(await service.one(session, user.id, interview_id))
    return Response(text, media_type="text/calendar", headers={
        "Content-Disposition": 'attachment; filename="interview.ics"'})


async def _job(session: SessionDep, job_id: uuid.UUID) -> JobPosting:
    job = await session.get(JobPosting, job_id)
    if job is None:
        raise NotFoundError("Job not found")
    return job


@router.get("/jobs/{job_id}/interview-prep", response_model=PrepOut)
async def get_prep(job_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> PrepOut:
    row = await session.scalar(select(InterviewPrep).where(
        InterviewPrep.user_id == user.id, InterviewPrep.job_posting_id == job_id)
        .execution_options(populate_existing=True))
    if row is None:
        raise NotFoundError("Nothing prepared for this job yet")
    return PrepOut(**row.content, job_id=job_id, model=row.model, created_at=row.updated_at)


@router.post("/jobs/{job_id}/interview-prep", response_model=PrepOut,
             status_code=status.HTTP_201_CREATED)
async def make_prep(job_id: uuid.UUID, body: GenerateIn, user: CurrentUser, session: SessionDep,
                    llm: LLMDep) -> PrepOut:
    await _job(session, job_id)
    await prep_agent.run(session, prep_agent.PrepInput(user_id=user.id, job_id=job_id,
                                                       use_llm=body.use_llm), llm)
    await session.commit()
    return await get_prep(job_id, user, session)


@router.post("/jobs/{job_id}/interview-prep/practice", response_model=PracticeOut)
async def practice(job_id: uuid.UUID, body: PracticeIn, user: CurrentUser, session: SessionDep,
                   llm: LLMDep) -> PracticeOut:
    """Feedback on a practice answer. The answer is not stored."""
    job = await _job(session, job_id)
    out = await prep_agent.practice(session, user.id, job, body.question, body.answer, llm)
    await session.commit()
    return out
