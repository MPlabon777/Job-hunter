"""Applications driven by the Central Orchestrator, plus agent activity for the dashboard."""

import uuid

from fastapi import APIRouter, status
from sqlalchemy import select

from app.agents.orchestrator import graph as orchestrator
from app.agents.orchestrator.checkpoint import checkpointer
from app.api.deps import (
    CurrentUser,
    LLMDep,
    PipelineSessionmakerDep,
    SessionDep,
    StorageDep,
)
from app.core.config import get_settings
from app.core.errors import ConflictError, NotFoundError
from app.db.enums import ApplicationStatus
from app.db.models import (
    AgentLog,
    AgentRun,
    Application,
    ApprovalRequest,
    Company,
    JobPosting,
)
from app.schemas.agents import (
    AgentLogOut,
    AgentRunDetail,
    AgentRunOut,
    ApplicationDetail,
    ApplicationEventOut,
    ApplicationOut,
    ApprovalOut,
    DocumentDecision,
    PipelineOut,
    PrepareApplicationIn,
    StatusUpdate,
)
from app.services import applications as apps
from app.services import audit

router = APIRouter(tags=["applications"])


async def _app_out(session: SessionDep, app: Application) -> ApplicationOut:
    row = (await session.execute(
        select(JobPosting.title, Company.name)
        .outerjoin(Company, Company.id == JobPosting.company_id)
        .where(JobPosting.id == app.job_posting_id))).first()
    out = ApplicationOut.model_validate(app)
    if row:
        out.job_title, out.company = row[0], row[1]
    return out


async def _pipeline_out(session: SessionDep, user_id: uuid.UUID,
                        result: orchestrator.PipelineResult) -> PipelineOut:
    session.expire_all()
    app = await apps.get(session, user_id, uuid.UUID(result["application_id"]))
    state = result["state"]
    return PipelineOut(application=await _app_out(session, app), status=result["status"],
                       halt_reason=state.get("halt_reason"), steps=state.get("steps", []),
                       score=state.get("score"))


@router.post("/jobs/{job_id}/applications", response_model=PipelineOut | dict[str, str],
             status_code=status.HTTP_202_ACCEPTED)
async def prepare_application(
    job_id: uuid.UUID, body: PrepareApplicationIn, user: CurrentUser, session: SessionDep,
    llm: LLMDep, storage: StorageDep, sessionmaker: PipelineSessionmakerDep,
) -> PipelineOut | dict[str, str]:
    """Run the orchestrated pipeline: score, analyze, draft resume and cover letter, then
    stop for the user's approval. Never submits anything."""
    if await session.get(JobPosting, job_id) is None:
        raise NotFoundError("Job not found")
    if not get_settings().celery_eager:
        from app.workers.tasks import prepare_application as task

        app = await apps.get_or_create(session, user.id, job_id, "user")
        await session.commit()
        queued = task.delay(str(user.id), str(job_id), body.use_llm, body.force)
        return {"status": "queued", "application_id": str(app.id), "task_id": queued.id}
    await session.commit()  # release the request transaction before the pipeline runs
    deps = orchestrator.PipelineDeps(sessionmaker=sessionmaker, llm=llm, storage=storage)
    async with checkpointer() as saver:
        result = await orchestrator.start(deps, saver, user.id, job_id, use_llm=body.use_llm,
                                          force=body.force)
    return await _pipeline_out(session, user.id, result)


@router.get("/applications", response_model=list[ApplicationOut])
async def list_applications(user: CurrentUser, session: SessionDep,
                            status_filter: ApplicationStatus | None = None
                            ) -> list[ApplicationOut]:
    q = select(Application).where(Application.user_id == user.id)
    if status_filter:
        q = q.where(Application.status == status_filter)
    rows = (await session.scalars(q.order_by(Application.updated_at.desc()).limit(200))).all()
    return [await _app_out(session, a) for a in rows]


@router.get("/applications/{app_id}", response_model=ApplicationDetail)
async def get_application(app_id: uuid.UUID, user: CurrentUser,
                          session: SessionDep) -> ApplicationDetail:
    app = await apps.get(session, user.id, app_id)
    base = await _app_out(session, app)
    approvals = await session.scalars(
        select(ApprovalRequest).where(ApprovalRequest.application_id == app.id)
        .order_by(ApprovalRequest.created_at.desc()))
    return ApplicationDetail(
        **base.model_dump(),
        events=[ApplicationEventOut.model_validate(e) for e in await apps.events(session,
                                                                                  app.id)],
        approvals=[ApprovalOut.model_validate(a) for a in approvals],
    )


@router.post("/applications/{app_id}/documents/decision", response_model=PipelineOut)
async def decide_application_documents(
    app_id: uuid.UUID, body: DocumentDecision, user: CurrentUser, session: SessionDep,
    llm: LLMDep, storage: StorageDep, sessionmaker: PipelineSessionmakerDep,
) -> PipelineOut:
    await apps.get(session, user.id, app_id)
    await session.commit()
    deps = orchestrator.PipelineDeps(sessionmaker=sessionmaker, llm=llm, storage=storage)
    async with checkpointer() as saver:
        result = await orchestrator.decide_documents(deps, saver, user.id, app_id,
                                                     approved=body.approved,
                                                     reason=body.reason)
    if result["status"] == "busy":
        raise ConflictError("This application is being processed; try again shortly")
    if result["status"] == "halted" and result["state"].get("halt_reason", "").startswith("No "):
        raise ConflictError(result["state"]["halt_reason"])
    return await _pipeline_out(session, user.id, result)


@router.patch("/applications/{app_id}/status", response_model=ApplicationOut)
async def update_status(app_id: uuid.UUID, body: StatusUpdate, user: CurrentUser,
                        session: SessionDep) -> ApplicationOut:
    """Record outcomes that happen outside the system (interview invite, rejection, an
    application the user submitted by hand)."""
    app = await apps.get(session, user.id, app_id)
    if body.status not in apps.USER_SETTABLE:
        raise ConflictError(f"{body.status} is set by the system, not by hand")
    if not await apps.acquire_lock(session, app.id, f"user:{user.id}"):
        raise ConflictError("This application is being processed; try again shortly")
    evidence = {"note": body.note} if body.note else {}
    if body.status == ApplicationStatus.APPLIED:
        await apps.mark_applied_manually(session, app, evidence)
    else:
        await apps.transition(session, app, body.status, "user", evidence)
    await apps.release_lock(session, app.id, f"user:{user.id}")
    await audit.record(session, user_id=user.id, action="application.status_set",
                       target_type="application", target_id=app.id,
                       details={"status": body.status})
    await session.commit()
    await session.refresh(app)
    return await _app_out(session, app)


# ---- agent activity -----------------------------------------------------------------------

@router.get("/agent-runs", response_model=list[AgentRunOut])
async def list_agent_runs(user: CurrentUser, session: SessionDep, agent: str | None = None,
                          limit: int = 50) -> list[AgentRunOut]:
    q = select(AgentRun).where(AgentRun.user_id == user.id)
    if agent:
        q = q.where(AgentRun.agent == agent)
    rows = await session.scalars(q.order_by(AgentRun.started_at.desc())
                                 .limit(max(1, min(limit, 200))))
    return [AgentRunOut.model_validate(r) for r in rows]


@router.get("/agent-runs/{run_id}", response_model=AgentRunDetail)
async def get_agent_run(run_id: uuid.UUID, user: CurrentUser,
                        session: SessionDep) -> AgentRunDetail:
    run = await session.get(AgentRun, run_id)
    if run is None or run.user_id != user.id:
        raise NotFoundError("Agent run not found")
    logs = await session.scalars(select(AgentLog).where(AgentLog.run_id == run.id)
                                 .order_by(AgentLog.created_at))
    return AgentRunDetail(**AgentRunOut.model_validate(run).model_dump(),
                          logs=[AgentLogOut.model_validate(log) for log in logs])
