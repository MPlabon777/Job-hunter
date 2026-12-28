"""Central Orchestrator: the LangGraph workflow that drives one application.

    guard -> filter -> research -> resume -> cover_letter -> document_approval (interrupt)
          -> fill_preview -> submission_approval (interrupt, assisted) -> submit

* Agents never call each other. Each node calls one agent with a typed input, stores the
  typed output's IDs in the graph state, and the graph decides what runs next.
* State is checkpointed per thread ("application:<id>"), so a workflow paused for approval
  resumes exactly where it stopped, in any process.
* The orchestrator holds the application's row lock for the whole run, so no other agent or
  worker can change the same application concurrently.
* An application started from Easy apply skips the separate document approval: the user reviews
  the documents together with the filled form, in one step, before anything is submitted.
  Autonomous mode submits it unseen only when automatic document approval is on too.
* Every node re-checks the global pause switch. Documents are approved by the user, or, only
  in autonomous mode with the password-confirmed auto-approve setting, by policy.
* Submission happens only in the submit node, through the Application agent, which enforces
  the host allowlist, limits and the approved preview hash.
"""

import hashlib
import json
import operator
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, RunnableConfig, interrupt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.application import agent as application_agent
from app.agents.cover_letter import agent as cover_letter_agent
from app.agents.filtering import agent as filtering_agent
from app.agents.research import agent as research_agent
from app.agents.resume import agent as resume_agent
from app.automation.browser import BrowserFactory, chromium_page
from app.core.ids import uuid7
from app.core.logging import get_logger
from app.db.enums import ApplicationStatus, ApprovalStatus, AutomationMode, DocumentStatus
from app.db.models import (
    Application,
    ApprovalRequest,
    Company,
    CoverLetter,
    JobMatch,
    JobPosting,
    ResumeVersion,
    UserPreferences,
)
from app.db.session import set_session_user
from app.llm.provider import LLMProvider
from app.services import applications as apps
from app.services.audit import record as audit
from app.services.notifications import notify
from app.services.storage import Storage

log = get_logger(__name__)
ACTOR = "orchestrator"
PROMISES = (apps.CHECK_FIRST, apps.CHECK_DOCUMENTS)


class PipelineState(TypedDict, total=False):
    user_id: str
    job_id: str
    application_id: str
    use_llm: bool
    force: bool
    easy_apply: bool  # one review of documents and form together
    needs_review: bool
    score: int | None
    category: str | None
    analysis_id: str | None
    resume_version_id: str | None
    cover_letter_id: str | None
    approval_request_id: str | None
    outcome: str | None
    halt_reason: str | None
    entry: str  # "prepare" (full pipeline) or "submission" (fill, approve, submit)
    preview_hash: str | None
    submission_approval_id: str | None
    apply_outcome: str | None
    steps: Annotated[list[str], operator.add]


@dataclass
class PipelineDeps:
    sessionmaker: async_sessionmaker[AsyncSession]
    llm: LLMProvider
    storage: Storage
    browser: BrowserFactory = chromium_page

    def apply_deps(self) -> application_agent.ApplyDeps:
        return application_agent.ApplyDeps(sessionmaker=self.sessionmaker,
                                           storage=self.storage, browser=self.browser)


def _deps(config: RunnableConfig) -> PipelineDeps:
    return config["configurable"]["deps"]  # type: ignore[no-any-return]


class _UserSession:
    def __init__(self, deps: PipelineDeps, user_id: str) -> None:
        self.deps, self.user_id = deps, uuid.UUID(user_id)

    async def __aenter__(self) -> AsyncSession:
        self.session = self.deps.sessionmaker()
        await set_session_user(self.session, self.user_id)
        return self.session

    async def __aexit__(self, exc_type: object, *_: object) -> None:
        if exc_type is None:
            await self.session.commit()
        else:
            await self.session.rollback()
        await self.session.close()


async def _paused(session: AsyncSession, user_id: uuid.UUID) -> bool:
    prefs = await session.get(UserPreferences, user_id)
    return bool(prefs and prefs.automation_paused)


async def _auto_documents(session: AsyncSession, user_id: uuid.UUID) -> bool:
    """Autonomous mode with automatic document approval (password-confirmed, off by default)."""
    prefs = await session.get(UserPreferences, user_id)
    return bool(prefs and prefs.automation_mode == AutomationMode.AUTONOMOUS
                and prefs.auto_approve_documents and not prefs.automation_paused)


async def _application(session: AsyncSession, state: PipelineState) -> Application:
    app = await session.get(Application, uuid.UUID(state["application_id"]))
    assert app is not None
    return app


# --- nodes ---------------------------------------------------------------------------------

async def guard(state: PipelineState, config: RunnableConfig) -> dict[str, Any]:
    async with _UserSession(_deps(config), state["user_id"]) as session:
        prefs = await session.get(UserPreferences, uuid.UUID(state["user_id"]))
        if prefs is None:
            return {"halt_reason": "Set your job preferences first", "steps": ["guard"]}
        if prefs.automation_paused:
            return {"halt_reason": "Automation is paused", "steps": ["guard"]}
        return {"steps": ["guard"]}


async def filter_job(state: PipelineState, config: RunnableConfig) -> dict[str, Any]:
    deps = _deps(config)
    async with _UserSession(deps, state["user_id"]) as session:
        user_id, job_id = uuid.UUID(state["user_id"]), uuid.UUID(state["job_id"])
        await filtering_agent.run(session, filtering_agent.FilteringInput(
            user_id=user_id, job_ids=[job_id], use_llm=state.get("use_llm", True)), deps.llm)
        match = await session.scalar(
            select(JobMatch).where(JobMatch.user_id == user_id, JobMatch.job_posting_id == job_id)
            .order_by(JobMatch.created_at.desc()))
        prefs = await session.get(UserPreferences, user_id)
        assert match is not None and prefs is not None
        update: dict[str, Any] = {"score": match.score, "category": match.category,
                                  "steps": ["filter"]}
        if not state.get("force"):
            if not match.hard_filter_passed:
                update["halt_reason"] = ("Rejected by your rules: "
                                         + "; ".join(match.rejection_reasons))
            elif (match.score or 0) < prefs.min_match_score:
                update["halt_reason"] = (f"Score {match.score} is below your minimum of "
                                         f"{prefs.min_match_score}")
        return update


async def research(state: PipelineState, config: RunnableConfig) -> dict[str, Any]:
    deps = _deps(config)
    async with _UserSession(deps, state["user_id"]) as session:
        if await _paused(session, uuid.UUID(state["user_id"])):
            return {"halt_reason": "Automation is paused", "steps": ["research"]}
        out = await research_agent.run(session, research_agent.ResearchInput(
            user_id=uuid.UUID(state["user_id"]), job_id=uuid.UUID(state["job_id"]),
            use_llm=state.get("use_llm", True)), deps.llm)
        app = await _application(session, state)
        app.ats_type = out.ats_type
        await apps.advance_to(session, app, ApplicationStatus.ANALYZED, ACTOR,
                              {"analysis_id": str(out.analysis_id), "score": state.get("score")})
        update: dict[str, Any] = {"analysis_id": str(out.analysis_id), "steps": ["research"]}
        if "posting_closed" in out.legitimacy_flags and (state.get("easy_apply")
                                                          or not state.get("force")):
            update["halt_reason"] = "The posting is closed"
        return update


async def resume(state: PipelineState, config: RunnableConfig) -> dict[str, Any]:
    deps = _deps(config)
    async with _UserSession(deps, state["user_id"]) as session:
        if await _paused(session, uuid.UUID(state["user_id"])):
            return {"halt_reason": "Automation is paused", "steps": ["resume"]}
        out = await resume_agent.run(session, resume_agent.ResumeInput(
            user_id=uuid.UUID(state["user_id"]), job_id=uuid.UUID(state["job_id"]),
            use_llm=state.get("use_llm", True)), deps.llm, deps.storage)
        return {"resume_version_id": str(out.resume_version_id), "steps": ["resume"]}


async def cover_letter(state: PipelineState, config: RunnableConfig) -> dict[str, Any]:
    deps = _deps(config)
    async with _UserSession(deps, state["user_id"]) as session:
        user_id = uuid.UUID(state["user_id"])
        if await _paused(session, user_id):
            return {"halt_reason": "Automation is paused", "steps": ["cover_letter"]}
        out = await cover_letter_agent.run(session, cover_letter_agent.CoverLetterInput(
            user_id=user_id, job_id=uuid.UUID(state["job_id"]),
            use_llm=state.get("use_llm", True)), deps.llm, deps.storage)
        await session.flush()
        app = await _application(session, state)
        app.resume_version_id = uuid.UUID(state["resume_version_id"])  # type: ignore[arg-type]
        app.cover_letter_id = out.cover_letter_id
        await apps.advance_to(session, app, ApplicationStatus.MATERIALS_PREPARED, ACTOR, {
            "resume_version_id": state["resume_version_id"],
            "cover_letter_id": str(out.cover_letter_id)})
        await apps.transition(session, app, ApplicationStatus.PENDING_APPROVAL, ACTOR)
        snapshot: dict[str, Any] = {"application_id": state["application_id"],
                                    "resume_version_id": state["resume_version_id"],
                                    "cover_letter_id": str(out.cover_letter_id)}
        if state.get("easy_apply"):
            snapshot[application_agent.EASY_APPLY] = True  # reviewed with the filled form
        # Any older pending document approval for this application is superseded.
        for old in (await session.scalars(select(ApprovalRequest).where(
                ApprovalRequest.application_id == app.id,
                ApprovalRequest.kind == "documents",
                ApprovalRequest.status == ApprovalStatus.PENDING))).all():
            old.status = ApprovalStatus.SUPERSEDED
        approval = ApprovalRequest(
            id=uuid7(), user_id=user_id, application_id=app.id, kind="documents",
            payload_snapshot=snapshot,
            snapshot_hash=hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode())
            .hexdigest(),
            status=ApprovalStatus.PENDING)
        session.add(approval)
        job = await session.get(JobPosting, app.job_posting_id)
        company = await session.get(Company, job.company_id) if job and job.company_id else None
        if not state.get("easy_apply") and (
                await apps.promised(session, app.id, *PROMISES)
                or not await _auto_documents(session, user_id)):
            notify(session, user_id, "approval_needed",
                   f"Review documents: {job.title if job else 'job'}"
                   + (f" at {company.name}" if company else ""),
                   "A tailored resume and cover letter are ready for your approval.",
                   f"/applications/{app.id}")
        return {"cover_letter_id": str(out.cover_letter_id),
                "approval_request_id": str(approval.id), "steps": ["cover_letter"]}


async def document_approval(state: PipelineState, config: RunnableConfig) -> dict[str, Any]:
    # Autonomous mode with automatic document approval (password-confirmed, off by default)
    # skips the interrupt. The check is a read, so re-running this node on resume is safe;
    # otherwise interrupt() comes first, since LangGraph re-runs the node from the top.
    async with _UserSession(_deps(config), state["user_id"]) as session:
        auto = (await _auto_documents(session, uuid.UUID(state["user_id"]))
                and not await apps.promised(
                    session, uuid.UUID(state["application_id"]), *PROMISES))
    if auto:
        decision: dict[str, Any] = {"approved": True, "reason": "automatic approval policy"}
    elif state.get("easy_apply"):
        # The user pressed Apply: fill the form with these documents, then review both.
        decision = {"approved": True, "reason": "easy apply: reviewed with the filled form"}
    else:
        decision = interrupt({"kind": "documents", "application_id": state["application_id"],
                              "resume_version_id": state.get("resume_version_id"),
                              "cover_letter_id": state.get("cover_letter_id")})
    approved = bool(decision.get("approved"))
    reason = decision.get("reason")
    decider = "auto_policy" if auto else "user"
    async with _UserSession(_deps(config), state["user_id"]) as session:
        user_id = uuid.UUID(state["user_id"])
        now = datetime.now(UTC)
        new_doc_status = DocumentStatus.APPROVED if approved else DocumentStatus.REJECTED
        docs: list[ResumeVersion | CoverLetter | None] = []
        if state.get("resume_version_id"):
            docs.append(await session.get(ResumeVersion, uuid.UUID(state["resume_version_id"])))  # type: ignore[arg-type]
        if state.get("cover_letter_id"):
            docs.append(await session.get(CoverLetter, uuid.UUID(state["cover_letter_id"])))  # type: ignore[arg-type]
        for doc in docs:
            if doc is not None and doc.status == DocumentStatus.DRAFT:
                doc.status, doc.decided_at = new_doc_status, now
        approval = await session.get(ApprovalRequest,
                                     uuid.UUID(state["approval_request_id"]))  # type: ignore[arg-type]
        if approval is not None and approval.status == ApprovalStatus.PENDING:
            approval.status = ApprovalStatus.APPROVED if approved else ApprovalStatus.REJECTED
            approval.decided_at = now
        app = await _application(session, state)
        prefs = await session.get(UserPreferences, user_id)
        mode = prefs.automation_mode if prefs else AutomationMode.RESEARCH_ONLY
        if not approved:
            await apps.transition(session, app, ApplicationStatus.MATERIALS_PREPARED, decider,
                                  {"decision": "rejected", "reason": reason})
            outcome = "materials_rejected"
        elif mode == AutomationMode.RESEARCH_ONLY:
            await apps.transition(session, app, ApplicationStatus.MATERIALS_PREPARED, decider,
                                  {"decision": "approved", "mode": mode})
            outcome = "approved_research_only"
        else:
            await apps.transition(session, app, ApplicationStatus.READY_TO_SUBMIT, decider,
                                  {"decision": "approved", "mode": mode})
            outcome = "ready_to_submit"
        await audit(session, user_id=user_id, actor=decider,
                    action="documents.approved" if approved else "documents.rejected",
                    target_type="application", target_id=str(app.id),
                    details={"resume_version_id": state.get("resume_version_id"),
                              "cover_letter_id": state.get("cover_letter_id")})
        return {"outcome": outcome, "steps": ["document_approval"]}


async def fill_preview(state: PipelineState, config: RunnableConfig) -> dict[str, Any]:
    """Application agent, preview mode: open the official form, fill it, stop before submit."""
    deps = _deps(config)
    out = await application_agent.run(deps.apply_deps(), application_agent.ApplyInput(
        user_id=uuid.UUID(state["user_id"]), application_id=uuid.UUID(state["application_id"]),
        mode="preview"))
    update: dict[str, Any] = {"apply_outcome": out.outcome, "steps": ["fill_preview"]}
    if out.outcome == "preview_ready":
        update["preview_hash"] = out.preview_hash
        update["submission_approval_id"] = str(out.approval_request_id)
        update["needs_review"] = out.needs_review
    else:
        update["halt_reason"] = out.detail
    return update


async def submission_approval(state: PipelineState, config: RunnableConfig) -> dict[str, Any]:
    decision = interrupt({"kind": "submission", "application_id": state["application_id"],
                          "preview_hash": state.get("preview_hash")})
    approved = bool(decision.get("approved"))
    async with _UserSession(_deps(config), state["user_id"]) as session:
        user_id = uuid.UUID(state["user_id"])
        approval = await session.get(ApprovalRequest,
                                     uuid.UUID(state["submission_approval_id"]))  # type: ignore[arg-type]
        app = await _application(session, state)
        expected = decision.get("expected_hash")
        if (approval is None or approval.status != ApprovalStatus.PENDING
                or (expected and expected != approval.snapshot_hash)):
            return {"halt_reason": "This submission preview is no longer current",
                    "steps": ["submission_approval"]}
        approval.status = ApprovalStatus.APPROVED if approved else ApprovalStatus.REJECTED
        approval.decided_at = datetime.now(UTC)
        await apps.transition(session, app, ApplicationStatus.READY_TO_SUBMIT, "user", {
            "decision": "approved" if approved else "rejected", "kind": "submission",
            "preview_hash": approval.snapshot_hash, "reason": decision.get("reason")})
        await audit(session, user_id=user_id, actor="user",
                    action="submission.approved" if approved else "submission.rejected",
                    target_type="application", target_id=str(app.id),
                    details={"preview_hash": approval.snapshot_hash})
        if not approved:
            return {"halt_reason": "You declined this submission",
                    "outcome": "submission_rejected", "steps": ["submission_approval"]}
        return {"preview_hash": approval.snapshot_hash, "steps": ["submission_approval"]}


async def submit(state: PipelineState, config: RunnableConfig) -> dict[str, Any]:
    deps = _deps(config)
    out = await application_agent.run(deps.apply_deps(), application_agent.ApplyInput(
        user_id=uuid.UUID(state["user_id"]), application_id=uuid.UUID(state["application_id"]),
        mode="submit", expected_hash=state.get("preview_hash")))
    update: dict[str, Any] = {"apply_outcome": out.outcome, "steps": ["submit"]}
    if out.outcome == "applied":
        update["outcome"] = "applied"
    else:
        update["halt_reason"] = out.detail
    return update


def _after_guard(state: PipelineState) -> str:
    if state.get("halt_reason"):
        return END
    return "fill_preview" if state.get("entry") == "submission" else "filter"


def _after_documents(state: PipelineState) -> str:
    return "fill_preview" if state.get("outcome") == "ready_to_submit" else END


async def _route_preview(state: PipelineState, config: RunnableConfig) -> str:
    if state.get("halt_reason"):
        return END
    if state.get("needs_review"):
        return "submission_approval"
    async with _UserSession(_deps(config), state["user_id"]) as session:
        prefs = await session.get(UserPreferences, uuid.UUID(state["user_id"]))
        autonomous = bool(prefs and prefs.automation_mode == AutomationMode.AUTONOMOUS)
    return "submit" if autonomous else "submission_approval"


def _next(after: str) -> Any:
    def route(state: PipelineState) -> str:
        return END if state.get("halt_reason") else after
    return route


def build_graph(checkpointer: BaseCheckpointSaver | None) -> Any:  # type: ignore[type-arg]
    g = StateGraph(PipelineState)
    g.add_node("guard", guard)
    g.add_node("filter", filter_job)
    g.add_node("research", research)
    g.add_node("resume", resume)
    g.add_node("cover_letter", cover_letter)
    g.add_node("document_approval", document_approval)
    g.add_node("fill_preview", fill_preview)
    g.add_node("submission_approval", submission_approval)
    g.add_node("submit", submit)
    g.add_edge(START, "guard")
    g.add_conditional_edges("guard", _after_guard)
    g.add_conditional_edges("filter", _next("research"))
    g.add_conditional_edges("research", _next("resume"))
    g.add_conditional_edges("resume", _next("cover_letter"))
    g.add_conditional_edges("cover_letter", _next("document_approval"))
    g.add_conditional_edges("document_approval", _after_documents)
    g.add_conditional_edges("fill_preview", _route_preview)
    g.add_conditional_edges("submission_approval", _next("submit"))
    g.add_edge("submit", END)
    return g.compile(checkpointer=checkpointer)


# --- public API ----------------------------------------------------------------------------

PipelineStatus = Literal["halted", "awaiting_document_approval",
                         "awaiting_submission_approval", "completed", "busy"]


class PipelineResult(TypedDict):
    application_id: str
    status: PipelineStatus
    state: dict[str, Any]


def thread_id(application_id: uuid.UUID | str) -> str:
    return f"application:{application_id}"


async def _record_stop(deps: PipelineDeps, user_id: uuid.UUID, app_id: uuid.UUID,
                       reason: str) -> None:
    """Keep why a run stopped on the application's timeline. A background run has nobody to
    return the reason to. (Questions, manual steps and unconfirmed
    submissions already leave their own record.)"""
    async with _UserSession(deps, str(user_id)) as session:
        app = await session.get(Application, app_id)
        if app is not None:
            apps.note(session, app, ACTOR, {apps.STOPPED: reason})


async def _run(
    deps: PipelineDeps, saver: BaseCheckpointSaver, app_id: uuid.UUID,  # type: ignore[type-arg]
    user_id: uuid.UUID, graph_input: Any, *, reset: bool = False,
) -> PipelineResult:
    owner = f"orchestrator:{uuid7()}"
    async with _UserSession(deps, str(user_id)) as session:
        if not await apps.acquire_lock(session, app_id, owner):
            return {"application_id": str(app_id), "status": "busy", "state": {}}
        if reset:
            app = await session.get(Application, app_id)
            if app is not None and app.status == ApplicationStatus.PENDING_APPROVAL:
                await apps.transition(session, app, ApplicationStatus.MATERIALS_PREPARED, ACTOR,
                                      {"reason": "regenerating materials"})
    try:
        if reset:
            # A fresh start replaces any earlier run of this application's workflow; done
            # under the lock so a run in progress elsewhere is never disturbed.
            await saver.adelete_thread(thread_id(app_id))
        graph = build_graph(saver)
        config: RunnableConfig = {"configurable": {"thread_id": thread_id(app_id),
                                                   "deps": deps}}
        await graph.ainvoke(graph_input, config)
        snapshot = await graph.aget_state(config)
    finally:
        async with _UserSession(deps, str(user_id)) as session:
            await apps.release_lock(session, app_id, owner)
    values = dict(snapshot.values)
    if snapshot.next and "document_approval" in snapshot.next:
        status: PipelineStatus = "awaiting_document_approval"
    elif snapshot.next and "submission_approval" in snapshot.next:
        status = "awaiting_submission_approval"
    elif values.get("halt_reason"):
        status = "halted"
    else:
        status = "completed"
    if status == "halted" and values.get("apply_outcome") not in (
            "blocked", "needs_input", "uncertain", "already_applied"):
        await _record_stop(deps, user_id, app_id, str(values["halt_reason"]))
    log.info("orchestrator.run", application_id=str(app_id), status=status,
             steps=values.get("steps"))
    return {"application_id": str(app_id), "status": status, "state": values}


async def start(
    deps: PipelineDeps, saver: BaseCheckpointSaver, user_id: uuid.UUID,  # type: ignore[type-arg]
    job_id: uuid.UUID, *, use_llm: bool = True, force: bool = False, easy_apply: bool = False,
) -> PipelineResult:
    """Prepare an application for a job. Re-running restarts the workflow from the top and
    supersedes any pending document approval; the application row itself is reused."""
    async with _UserSession(deps, str(user_id)) as session:
        app = await apps.get_or_create(session, user_id, job_id, ACTOR)
        if app.status not in (ApplicationStatus.DISCOVERED, ApplicationStatus.SHORTLISTED,
                              ApplicationStatus.ANALYZED, ApplicationStatus.MATERIALS_PREPARED,
                              ApplicationStatus.PENDING_APPROVAL, ApplicationStatus.FAILED):
            return {"application_id": str(app.id), "status": "halted",
                    "state": {"halt_reason": f"Application is already {app.status}"}}
        app_id = app.id
    state: PipelineState = {"user_id": str(user_id), "job_id": str(job_id),
                            "application_id": str(app_id), "use_llm": use_llm, "force": force,
                            "easy_apply": easy_apply,
                            "halt_reason": None, "outcome": None, "entry": "prepare",
                            "steps": []}
    return await _run(deps, saver, app_id, user_id, state, reset=True)


async def easy_apply(deps: PipelineDeps, saver: BaseCheckpointSaver,  # type: ignore[type-arg]
                     user_id: uuid.UUID, job_id: uuid.UUID) -> PipelineResult:
    """The user pressed Apply on this job: documents and filled form in one go, whatever its
    score is now. A retry that already has its documents only fills the form again."""
    async with _UserSession(deps, str(user_id)) as session:
        app = await apps.get_or_create(session, user_id, job_id, "user")
        app_id, ready = app.id, app.status == ApplicationStatus.READY_TO_SUBMIT
    if ready:
        return await start_submission(deps, saver, user_id, app_id)
    return await start(deps, saver, user_id, job_id, force=True, easy_apply=True)


async def start_submission(
    deps: PipelineDeps, saver: BaseCheckpointSaver, user_id: uuid.UUID,  # type: ignore[type-arg]
    application_id: uuid.UUID,
) -> PipelineResult:
    """Fill the employer form for an application whose documents are approved, then either
    wait for submission approval (assisted) or submit (autonomous)."""
    async with _UserSession(deps, str(user_id)) as session:
        app = await apps.get(session, user_id, application_id)
        if app.status != ApplicationStatus.READY_TO_SUBMIT:
            return {"application_id": str(app.id), "status": "halted",
                    "state": {"halt_reason": f"Application is {app.status}, not ready to "
                                             "submit"}}
        job_id = app.job_posting_id
    state: PipelineState = {"user_id": str(user_id), "job_id": str(job_id),
                            "application_id": str(application_id), "halt_reason": None,
                            "outcome": None, "entry": "submission", "steps": []}
    return await _run(deps, saver, application_id, user_id, state, reset=True)


async def _resume(
    deps: PipelineDeps, saver: BaseCheckpointSaver, user_id: uuid.UUID,  # type: ignore[type-arg]
    application_id: uuid.UUID, node: str, decision: dict[str, Any],
) -> PipelineResult:
    graph = build_graph(saver)
    config: RunnableConfig = {"configurable": {"thread_id": thread_id(application_id),
                                               "deps": deps}}
    snapshot = await graph.aget_state(config)
    what = "document" if node == "document_approval" else "submission"
    if (not snapshot.next or node not in snapshot.next
            or snapshot.values.get("user_id") != str(user_id)):
        return {"application_id": str(application_id), "status": "halted",
                "state": {"halt_reason": f"No {what} approval is pending for this application"}}
    return await _run(deps, saver, application_id, user_id, Command(resume=decision))


async def decide_documents(
    deps: PipelineDeps, saver: BaseCheckpointSaver, user_id: uuid.UUID,  # type: ignore[type-arg]
    application_id: uuid.UUID, *, approved: bool, reason: str | None = None,
) -> PipelineResult:
    return await _resume(deps, saver, user_id, application_id, "document_approval",
                         {"approved": approved, "reason": reason})


async def decide_submission(
    deps: PipelineDeps, saver: BaseCheckpointSaver, user_id: uuid.UUID,  # type: ignore[type-arg]
    application_id: uuid.UUID, *, approved: bool, reason: str | None = None,
    expected_hash: str | None = None,
) -> PipelineResult:
    """`expected_hash` ties an approval given earlier (then run in the background) to the
    preview the user was looking at."""
    return await _resume(deps, saver, user_id, application_id, "submission_approval",
                         {"approved": approved, "reason": reason,
                          "expected_hash": expected_hash})
