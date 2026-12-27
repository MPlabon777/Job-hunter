"""The answer profile (filled once at sign-up) and the inbox of new questions.

Saving answers here is what lets applications go ahead without asking again: every waiting
application whose questions are now all answered is filled again straight away (assisted
mode then asks for approval; autonomous mode submits within the user's limits).
"""

import uuid

from fastapi import APIRouter, BackgroundTasks
from pydantic import BaseModel, Field

from app.agents.orchestrator import graph as orchestrator
from app.agents.orchestrator.checkpoint import checkpointer
from app.api.deps import (
    BrowserDep,
    CurrentUser,
    LLMDep,
    PipelineSessionmakerDep,
    SessionDep,
    StorageDep,
)
from app.core.config import get_settings
from app.core.logging import get_logger
from app.services import answer_profile as service
from app.services import applications as apps

router = APIRouter(prefix="/profile", tags=["profile"])
log = get_logger(__name__)


class AnswerProfileIn(BaseModel):
    answers: dict[str, str | None] = Field(max_length=200)


class InboxAnswerIn(BaseModel):
    question_id: str = Field(pattern=r"^q_[0-9a-f]{16}$")
    answer: str = Field(min_length=1, max_length=4000)


class SavedOut(BaseModel):
    saved: int
    resumed: list[uuid.UUID]


class InboxAnswerOut(BaseModel):
    saved_as: str
    resumed: list[uuid.UUID]


async def _resume_all(deps: orchestrator.PipelineDeps, user_id: uuid.UUID,
                      app_ids: list[uuid.UUID]) -> None:
    for app_id in app_ids:
        try:
            async with checkpointer() as saver:
                await orchestrator.start_submission(deps, saver, user_id, app_id)
        except Exception as exc:  # one application never stops the others
            log.warning("answers.resume_failed", application_id=str(app_id),
                        error=type(exc).__name__)


async def _resume_ready(session: SessionDep, user_id: uuid.UUID, background: BackgroundTasks,
                        deps: orchestrator.PipelineDeps) -> list[uuid.UUID]:
    ready = await service.ready_to_resume(session, user_id)
    if not ready:
        return []
    for app_id in ready:  # shown as being worked on from now, not when a worker gets to it
        apps.note(session, await apps.get(session, user_id, app_id), "user",
                  {apps.REQUESTED: "questions answered"})
    await session.commit()
    if get_settings().celery_eager:
        background.add_task(_resume_all, deps, user_id, ready)
    else:
        from app.workers.tasks import resume_submission

        for app_id in ready:
            resume_submission.delay(str(user_id), str(app_id))
    return ready


@router.get("/answer-profile", response_model=service.AnswerProfileOut)
async def get_answer_profile(user: CurrentUser,
                             session: SessionDep) -> service.AnswerProfileOut:
    return await service.get_profile(session, user.id)


@router.put("/answer-profile", response_model=SavedOut)
async def save_answer_profile(
    body: AnswerProfileIn, user: CurrentUser, session: SessionDep, background: BackgroundTasks,
    llm: LLMDep, storage: StorageDep, sessionmaker: PipelineSessionmakerDep, browser: BrowserDep,
) -> SavedOut:
    saved = await service.save_profile(session, user.id, body.answers)
    await session.commit()
    deps = orchestrator.PipelineDeps(sessionmaker=sessionmaker, llm=llm, storage=storage,
                                     browser=browser)
    resumed = await _resume_ready(session, user.id, background, deps)
    return SavedOut(saved=saved, resumed=resumed)


@router.get("/questions", response_model=list[service.InboxQuestion])
async def list_questions(user: CurrentUser,
                         session: SessionDep) -> list[service.InboxQuestion]:
    """Questions that stopped applications and have no saved answer yet, once each."""
    return await service.inbox(session, user.id)


@router.post("/questions/answer", response_model=InboxAnswerOut)
async def answer_question(
    body: InboxAnswerIn, user: CurrentUser, session: SessionDep, background: BackgroundTasks,
    llm: LLMDep, storage: StorageDep, sessionmaker: PipelineSessionmakerDep, browser: BrowserDep,
) -> InboxAnswerOut:
    key = await service.answer_question(session, user.id, body.question_id, body.answer)
    await session.commit()
    deps = orchestrator.PipelineDeps(sessionmaker=sessionmaker, llm=llm, storage=storage,
                                     browser=browser)
    resumed = await _resume_ready(session, user.id, background, deps)
    return InboxAnswerOut(saved_as=key, resumed=resumed)
