"""Easy apply: the one-tap path over the normal application workflow (services/easy_apply)."""

import uuid

from fastapi import APIRouter, BackgroundTasks, status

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
from app.schemas.easy_apply import (
    EasyApplyIn,
    EasyApplyOut,
    EasyApplyStarted,
    FeedOut,
    SendIn,
)
from app.services import audit, feed
from app.services import easy_apply as service

router = APIRouter(prefix="/easy-apply", tags=["easy-apply"])
log = get_logger(__name__)


async def _apply_all(deps: orchestrator.PipelineDeps, user_id: uuid.UUID,
                     job_ids: list[uuid.UUID]) -> None:
    """Without a worker (development), run the batch after the response is sent."""
    for job_id in job_ids:
        try:
            async with checkpointer() as saver:
                await orchestrator.easy_apply(deps, saver, user_id, job_id)
        except Exception as exc:  # one application never stops the others
            log.warning("easy_apply.failed", job_id=str(job_id), error=type(exc).__name__)


async def _send(deps: orchestrator.PipelineDeps, user_id: uuid.UUID, app_id: uuid.UUID,
                preview_hash: str) -> None:
    try:
        async with checkpointer() as saver:
            await orchestrator.decide_submission(deps, saver, user_id, app_id, approved=True,
                                                 expected_hash=preview_hash)
    except Exception as exc:
        log.warning("easy_apply.send_failed", application_id=str(app_id),
                    error=type(exc).__name__)


@router.get("", response_model=EasyApplyOut)
async def get_overview(user: CurrentUser, session: SessionDep) -> EasyApplyOut:
    """Jobs to apply to, best first, and where every current application stands."""
    return await service.overview(session, user.id)


@router.get("/jobs", response_model=FeedOut)
async def get_jobs(user: CurrentUser, session: SessionDep, llm: LLMDep,
                   company_id: uuid.UUID | None = None, hidden: bool = False) -> FeedOut:
    """Every open job found for the user, the ones inside their rules first. The rest say
    which rule they miss. `hidden` lists the ones marked not interested instead."""
    user_id = user.id
    if await feed.refresh_scores(session, user_id, llm):
        await session.commit()
    return await feed.jobs(session, user_id, company_id=company_id, hidden=hidden)


@router.post("/jobs/{job_id}/applied", response_model=dict[str, str])
async def applied_by_hand(job_id: uuid.UUID, user: CurrentUser, session: SessionDep
                          ) -> dict[str, str]:
    """The user applied on the employer's site themselves: track it, and never offer it again."""
    app = await service.applied_by_hand(session, user.id, job_id)
    await audit.record(session, action="application.status_set", user_id=user.id,
                       target_type="application", target_id=app.id,
                       details={"status": app.status.value, "via": "dashboard"})
    await session.commit()
    return {"application_id": str(app.id)}


@router.post("", response_model=EasyApplyStarted, status_code=status.HTTP_202_ACCEPTED)
async def apply(
    body: EasyApplyIn, user: CurrentUser, session: SessionDep, background: BackgroundTasks,
    llm: LLMDep, storage: StorageDep, sessionmaker: PipelineSessionmakerDep, browser: BrowserDep,
) -> EasyApplyStarted:
    """Tailor documents and fill the form for each job, in the background. Unless automatic
    document approval is on in autonomous mode, each one then waits for Send."""
    result = await service.claim(session, user.id, body.job_ids,
                                 review_first=body.job_ids if body.review_first else body.check)
    if result.started:
        await audit.record(session, action="easy_apply.start", user_id=user.id,
                           details={"job_ids": [str(j) for j in result.started],
                                    "review_first": [str(j) for j in result.review_first]})
    user_id = user.id
    await session.commit()
    if get_settings().celery_eager:
        deps = orchestrator.PipelineDeps(sessionmaker=sessionmaker, llm=llm, storage=storage,
                                         browser=browser)
        background.add_task(_apply_all, deps, user_id, result.started)
    else:
        from app.workers.tasks import easy_apply as task

        for job_id in result.started:
            task.delay(str(user_id), str(job_id))
    return result


@router.post("/{app_id}/send", response_model=dict[str, str],
             status_code=status.HTTP_202_ACCEPTED)
async def send(
    app_id: uuid.UUID, body: SendIn, user: CurrentUser, session: SessionDep,
    background: BackgroundTasks, llm: LLMDep, storage: StorageDep,
    sessionmaker: PipelineSessionmakerDep, browser: BrowserDep,
) -> dict[str, str]:
    """Submit the form exactly as previewed. Runs in the background, so a phone that locks or
    loses its connection does not interrupt it."""
    await service.claim_send(session, user.id, app_id, body.preview_hash)
    user_id = user.id
    await session.commit()
    if get_settings().celery_eager:
        deps = orchestrator.PipelineDeps(sessionmaker=sessionmaker, llm=llm, storage=storage,
                                         browser=browser)
        background.add_task(_send, deps, user_id, app_id, body.preview_hash)
    else:
        from app.workers.tasks import send_application

        send_application.delay(str(user_id), str(app_id), body.preview_hash)
    return {"status": "sending"}


@router.post("/{app_id}/skip", response_model=dict[str, str])
async def skip(app_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> dict[str, str]:
    app = await service.skip(session, user.id, app_id)
    await audit.record(session, action="easy_apply.skip", user_id=user.id,
                       target_type="application", target_id=app_id)
    await session.commit()
    return {"status": app.status.value}
