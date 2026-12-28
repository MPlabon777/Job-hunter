"""Application Automation agent: fill an employer's form from verified data, preview it,
and submit only when the user's automation mode and approvals allow it.

Safety properties enforced here (not by prompts):
* Navigation goes only to the job's official apply URL, and only to hosts on the allowlist
  unless the user has enabled live submission.
* Research-only mode and the global pause stop the agent before it opens a browser.
* Documents must be approved; answers come only from the mapping rules in automation/mapping.
* CAPTCHAs, sign-in walls and sensitive or unknown required questions stop the agent and
  create a request for the user. Nothing is bypassed or guessed.
* The status moves to SUBMITTING and is committed before the submit click. Anything that
  goes wrong after that point is SUBMISSION_UNCERTAIN, and the agent asks the ATS (when it
  can) whether the application exists before anyone may submit again.
* In assisted mode the submission must match the preview the user approved (hash check).
* Daily and total limits apply to every submission.
"""

import asyncio
import contextlib
import hashlib
import json
import tempfile
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field
from sqlalchemy import and_, delete, exists, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.base import agent_run
from app.agents.common.profile import CandidateProfile, load_profile
from app.answers.context import mapping_context
from app.automation.adapters.base import ATSAdapter, StatusCheck
from app.automation.adapters.registry import adapter_for
from app.automation.browser import BrowserFactory, chromium_page
from app.automation.fields import FormField
from app.automation.mapping import (
    Escalation,
    FilledField,
    MappingContext,
    MappingResult,
    map_fields,
)
from app.core.config import get_settings
from app.core.ids import uuid7
from app.core.logging import get_logger
from app.db.enums import ApplicationStatus as S
from app.db.enums import ApprovalStatus, AutomationMode, DocumentStatus
from app.db.models import (
    Application,
    ApplicationAnswer,
    ApplicationEvent,
    ApprovalRequest,
    Company,
    CoverLetter,
    JobPosting,
    ResumeVersion,
    UserPreferences,
    UserProfile,
)
from app.db.session import set_session_user
from app.services import applications as apps
from app.services import general_answers
from app.services.notifications import notify
from app.services.storage import Storage

log = get_logger(__name__)
MAX_STEPS = 6  # pages of a multi-step form, at most
ACTOR = "application_agent"
# Marks a documents approval given by pressing Apply, before the user saw the documents.
EASY_APPLY = "easy_apply"
# How long after an unconfirmed submission a "no record" answer from the ATS is trusted.
UNCERTAIN_GRACE = timedelta(minutes=10)

Outcome = Literal["preview_ready", "needs_input", "blocked", "not_allowed", "applied",
                  "uncertain", "failed", "changed", "already_applied", "limit_reached"]


class ApplyInput(BaseModel):
    user_id: uuid.UUID
    application_id: uuid.UUID
    mode: Literal["preview", "submit"]
    expected_hash: str | None = None  # the approved preview's hash (assisted mode)


class ApplyOutput(BaseModel):
    outcome: Outcome
    detail: str
    preview_hash: str | None = None
    approval_request_id: uuid.UUID | None = None
    escalations: list[Escalation] = Field(default_factory=list)
    confirmation: dict[str, Any] = Field(default_factory=dict)
    needs_review: bool = False  # the user must see the preview, whatever the mode


@dataclass
class ApplyDeps:
    sessionmaker: async_sessionmaker[AsyncSession]
    storage: Storage
    browser: BrowserFactory = chromium_page


class _Loaded(BaseModel):
    model_config = {"arbitrary_types_allowed": True}
    apply_url: str
    job_id: uuid.UUID
    job_title: str
    company: str | None
    status: S
    mode: AutomationMode
    paused: bool
    ctx: MappingContext
    resume_key: str | None
    letter_key: str | None
    resume_version_id: uuid.UUID | None
    cover_letter_id: uuid.UUID | None
    daily_limit: int
    total_limit: int | None
    problems: list[str]
    needs_review: bool = False
    # For general answers ("why us", salary, decline-to-answer demographics).
    candidate: CandidateProfile | None = None
    job: Any = None


async def _session(deps: ApplyDeps, user_id: uuid.UUID) -> AsyncSession:
    s = deps.sessionmaker()
    await set_session_user(s, user_id)
    return s


def host_allowed(url: str) -> bool:
    settings = get_settings()
    host = urlparse(url).hostname or ""
    return settings.live_submission_enabled or host in settings.submission_allowed_hosts


async def _needs_review(session: AsyncSession, app: Application,
                        prefs: UserPreferences | None) -> bool:
    """True when the current documents were approved by pressing Apply, so the user has not
    seen them, and automatic document approval does not cover them either."""
    if prefs and prefs.automation_mode == AutomationMode.AUTONOMOUS \
            and prefs.auto_approve_documents:
        return False
    latest = await session.scalar(
        select(ApprovalRequest).where(ApprovalRequest.application_id == app.id,
                                      ApprovalRequest.kind == "documents")
        .order_by(ApprovalRequest.created_at.desc(), ApprovalRequest.id.desc()).limit(1))
    return bool(latest and latest.payload_snapshot.get(EASY_APPLY))


async def _load(session: AsyncSession, user_id: uuid.UUID, app: Application) -> _Loaded:
    job = await session.get(JobPosting, app.job_posting_id)
    assert job is not None
    company = await session.get(Company, job.company_id) if job.company_id else None
    prefs = await session.get(UserPreferences, user_id)
    problems: list[str] = []
    resume = await session.get(ResumeVersion, app.resume_version_id) if app.resume_version_id \
        else None
    letter = await session.get(CoverLetter, app.cover_letter_id) if app.cover_letter_id else None
    if resume is None or resume.status != DocumentStatus.APPROVED:
        problems.append("The tailored resume has not been approved")
    if letter is not None and letter.status != DocumentStatus.APPROVED:
        problems.append("The cover letter has not been approved")
    ctx = await mapping_context(
        session, user_id, company=company.name if company else None,
        cover_letter_text=letter.content if letter and letter.status == DocumentStatus.APPROVED
        else None)
    return _Loaded(
        apply_url=job.apply_url or "", job_id=job.id, job_title=job.title,
        company=company.name if company else None, status=S(app.status),
        mode=prefs.automation_mode if prefs else AutomationMode.RESEARCH_ONLY,
        paused=bool(prefs and prefs.automation_paused), ctx=ctx,
        resume_key=resume.storage_key if resume else None,
        letter_key=letter.storage_key if letter else None,
        resume_version_id=resume.id if resume else None,
        cover_letter_id=letter.id if letter else None,
        daily_limit=prefs.daily_application_limit if prefs else 0,
        total_limit=prefs.total_application_limit if prefs else None, problems=problems,
        needs_review=await _needs_review(session, app, prefs),
        candidate=await load_profile(session, user_id), job=job)


def preview_hash(url: str, mapping: MappingResult, docs: dict[str, str]) -> str:
    """Stable digest of exactly what would be submitted. Files are identified by document
    id, not by their temporary path."""
    items = sorted((f.name, docs.get(f.value, f.value) if f.kind == "file" else f.value)
                   for f in mapping.filled)
    return hashlib.sha256(json.dumps({"url": url, "fields": items}).encode()).hexdigest()


async def _limit_problem(session: AsyncSession, user_id: uuid.UUID, app_id: uuid.UUID,
                         daily: int, total: int | None) -> str | None:
    start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    today = await session.scalar(select(func.count()).select_from(Application).where(
        Application.user_id == user_id, Application.id != app_id,
        or_(Application.submitted_at >= start,
            Application.status == S.SUBMITTING,
            # An unconfirmed submission may have gone through: it counts against the day it
            # happened, not against every day until someone confirms it.
            and_(Application.status == S.SUBMISSION_UNCERTAIN,
                 exists().where(ApplicationEvent.application_id == Application.id,
                                ApplicationEvent.to_status == S.SUBMISSION_UNCERTAIN,
                                ApplicationEvent.created_at >= start)))))
    if (today or 0) >= daily:
        return f"Daily application limit reached ({daily})"
    if total is not None:
        ever = await session.scalar(select(func.count()).select_from(Application).where(
            Application.user_id == user_id, Application.submitted_at.is_not(None)))
        if (ever or 0) >= total:
            return f"Total application limit reached ({total})"
    return None


def _safe(text: str | None) -> str:
    return "".join(c for c in (text or "") if c.isalnum()) or "Candidate"


async def run(deps: ApplyDeps, inp: ApplyInput) -> ApplyOutput:
    async with await _session(deps, inp.user_id) as session:
        app = await apps.get(session, inp.user_id, inp.application_id)
        if app.status in (S.APPLIED, S.UNDER_REVIEW, S.INTERVIEW, S.OFFER):
            return ApplyOutput(outcome="already_applied", detail="Already submitted")
        if app.status == S.SUBMISSION_UNCERTAIN:
            return ApplyOutput(outcome="not_allowed", detail="The last submission attempt is "
                               "unconfirmed; verify it before submitting again")
        data = await _load(session, inp.user_id, app)

    refusal = None
    if data.paused:
        refusal = "Automation is paused"
    elif data.mode == AutomationMode.RESEARCH_ONLY:
        refusal = "Research-only mode never submits applications"
    elif data.status != S.READY_TO_SUBMIT:
        refusal = f"Application is {data.status}, not ready to submit"
    elif data.problems:
        refusal = "; ".join(data.problems)
    elif not data.apply_url:
        refusal = "The job has no official application URL"
    elif not host_allowed(data.apply_url):
        refusal = ("Live submission to real employer sites is disabled. Enable it in the "
                   "server settings once you have approved live use.")
    adapter = adapter_for(data.apply_url) if not refusal else None
    if not refusal and adapter is None:
        refusal = f"No supported application adapter for {urlparse(data.apply_url).hostname}"
    if refusal:
        return ApplyOutput(outcome="not_allowed", detail=refusal)
    assert adapter is not None

    if inp.mode == "submit":
        async with await _session(deps, inp.user_id) as session:
            limit = await _limit_problem(session, inp.user_id, inp.application_id,
                                         data.daily_limit, data.total_limit)
        if limit:
            return ApplyOutput(outcome="limit_reached", detail=limit)

    with tempfile.TemporaryDirectory(prefix="jh-apply-") as tmp:
        name = f"{_safe(data.ctx.first_name)}_{_safe(data.ctx.last_name)}"
        docs: dict[str, str] = {}
        if data.resume_key:
            path = Path(tmp) / f"{name}_Resume.docx"
            path.write_bytes(await deps.storage.get(data.resume_key))
            data.ctx.resume_path = str(path)
            docs[str(path)] = f"resume_version:{data.resume_version_id}"
        if data.letter_key:
            path = Path(tmp) / f"{name}_Cover_Letter.docx"
            path.write_bytes(await deps.storage.get(data.letter_key))
            data.ctx.cover_letter_path = str(path)
            docs[str(path)] = f"cover_letter:{data.cover_letter_id}"
        async with await _session(deps, inp.user_id) as session:
            try:
                async with agent_run(session, inp.user_id, "application",
                                     thread_id=f"application:{inp.application_id}") as rec:
                    result = await _browse(deps, inp, data, adapter, docs, rec)
            finally:
                # Commit after agent_run has set the final status (succeeded or failed), so
                # the activity page never shows a finished run as still running.
                with contextlib.suppress(Exception):
                    await session.commit()
        return result


async def _browse(deps: ApplyDeps, inp: ApplyInput, data: _Loaded, adapter: ATSAdapter,
                  docs: dict[str, str], rec: Any) -> ApplyOutput:
    url = data.apply_url
    try:
        async with deps.browser() as page:
            rec.log(f"Opening the {adapter.name} application form", url=url)
            await page.goto(url, wait_until="domcontentloaded")
            problem = await adapter.verify_destination(page, url)
            if problem:
                rec.log("Destination check failed; stopping", level="warning", reason=problem)
                return await _blocked(deps, inp, data, "destination", problem)
            blocker = await adapter.detect_blocker(page)
            if blocker:
                rec.log(f"Stopped: {blocker.kind}", level="warning")
                return await _blocked(deps, inp, data, blocker.kind, blocker.detail)
            fields: list[Any] = []
            mapping = MappingResult()
            # Multi-step forms: fill each step, then move on, until the submit step shows or
            # a step needs the user. Single-page forms run this once.
            for step in range(MAX_STEPS):
                if step:
                    blocker = await adapter.detect_blocker(page)
                    if blocker:
                        rec.log(f"Stopped on step {step + 1}: {blocker.kind}", level="warning")
                        return await _blocked(deps, inp, data, blocker.kind, blocker.detail)
                step_fields = await adapter.extract_fields(page)
                step_map = map_fields(step_fields, data.ctx)
                _add_general_answers(step_fields, step_map, data)
                not_filled = await adapter.fill(page, step_map.filled)
                for label in not_filled:
                    step_map.escalations.append(Escalation(
                        name=label, label=label, required=True,
                        reason="Could not be filled on the page"))
                    step_map.filled = [f for f in step_map.filled if f.label != label]
                fields += step_fields
                mapping.filled += step_map.filled
                mapping.escalations += step_map.escalations
                mapping.skipped_optional += step_map.skipped_optional
                if not step_map.complete or not await adapter.advance(page):
                    break
                rec.log(f"Moved to step {step + 2} of the form")
            # Checked again now the page is fully rendered and filled: a single-page app can
            # show its CAPTCHA only after loading, and a form whose steps did not advance never
            # reaches its submit button.
            challenge = await adapter.detect_challenge(page)
            if challenge:
                rec.log("Stopped: captcha", level="warning")
                return await _blocked(deps, inp, data, challenge.kind, challenge.detail)
            if mapping.complete and not await adapter.submit_ready(page):
                rec.log("The form's submit button never appeared", level="warning")
                return await _blocked(deps, inp, data, "no_submit",
                                      "The form did not reach its submit step. Please finish "
                                      "this application yourself.")
            digest = preview_hash(url, mapping, docs)
            rec.log(f"Mapped {len(mapping.filled)} of {len(fields)} fields; "
                    f"{len(mapping.escalations)} need you",
                    sources={f.label: f.source for f in mapping.filled})
            shot = await page.screenshot(full_page=True)
            shot_key = f"users/{inp.user_id}/applications/{inp.application_id}/" \
                       f"{'preview' if inp.mode == 'preview' else 'filled'}-{uuid7()}.png"
            await deps.storage.put(shot_key, shot, "image/png")

            if not mapping.complete:
                return await _needs_input(deps, inp, data, mapping, digest, docs)
            if inp.mode == "preview":
                return await _preview(deps, inp, data, mapping, digest, docs, shot_key)
            if inp.expected_hash and inp.expected_hash != digest:
                rec.log("Form differs from the approved preview; not submitting",
                        level="warning")
                return await _changed(deps, inp)
            return await _submit(deps, inp, data, adapter, page, digest, shot_key, rec)
    except Exception as exc:  # browser crash, timeout before submission, network failure
        log.warning("application.browser_failed", application_id=str(inp.application_id),
                    error=type(exc).__name__)
        rec.log("Browser session failed before submission; nothing was submitted",
                level="error", error=type(exc).__name__)
        return ApplyOutput(outcome="failed", detail=f"Browser failed: {type(exc).__name__}. "
                                                    "Nothing was submitted; safe to retry.")


def _add_general_answers(fields: list[FormField], mapping: MappingResult,
                         data: _Loaded) -> None:
    """Answer what the user asked to have answered generally: "why us" and "about you" from
    verified facts, salary and start date as open to discussion, and the form's own
    decline option for a demographic question the user saved no answer to."""
    if data.candidate is None:
        return
    filled = {f.name for f in mapping.filled}
    never = {e.name for e in mapping.escalations if e.always_ask}
    for f in fields:
        if f.name in filled or f.name in never or f.kind in ("file", "hidden", "password"):
            continue
        ga = general_answers.answer(f, data.candidate, data.job, data.company)
        if ga is None:
            continue
        mapping.filled.append(FilledField(
            name=f.name, label=f.label, kind=f.kind, value=ga.value, source="general_answer",
            source_ref=ga.kind, sensitive=general_answers.is_demographic(f),
            required=f.required))
        mapping.escalations = [e for e in mapping.escalations if e.name != f.name]
        mapping.skipped_optional = [x for x in mapping.skipped_optional if x != f.label]


async def _store_answers(session: AsyncSession, inp: ApplyInput, mapping: MappingResult,
                         docs: dict[str, str]) -> list[dict[str, Any]]:
    await session.execute(delete(ApplicationAnswer).where(
        ApplicationAnswer.application_id == inp.application_id))
    rows = []
    for f in mapping.filled:
        value = docs.get(f.value, f.value) if f.kind == "file" else f.value
        answer = ApplicationAnswer(id=uuid7(), user_id=inp.user_id,
                                   application_id=inp.application_id, field_label=f.label[:1000],
                                   field_type=f.kind, answer=value, source=f.source,
                                   source_ref=f.source_ref, sensitive=f.sensitive)
        session.add(answer)
        rows.append({"label": f.label, "source": f.source, "sensitive": f.sensitive,
                     "kind": f.kind, "answer_id": str(answer.id)})
    return rows


async def _supersede(session: AsyncSession, app_id: uuid.UUID, kinds: tuple[str, ...]) -> None:
    for old in (await session.scalars(select(ApprovalRequest).where(
            ApprovalRequest.application_id == app_id, ApprovalRequest.kind.in_(kinds),
            ApprovalRequest.status == ApprovalStatus.PENDING))).all():
        old.status = ApprovalStatus.SUPERSEDED


def _approval(inp: ApplyInput, kind: str, snapshot: dict[str, Any], digest: str,
              hours: int = 72) -> ApprovalRequest:
    return ApprovalRequest(id=uuid7(), user_id=inp.user_id, application_id=inp.application_id,
                           kind=kind, payload_snapshot=snapshot, snapshot_hash=digest,
                           status=ApprovalStatus.PENDING,
                           expires_at=datetime.now(UTC) + timedelta(hours=hours))


def _title(data: _Loaded) -> str:
    return data.job_title + (f" at {data.company}" if data.company else "")


async def _blocked(deps: ApplyDeps, inp: ApplyInput, data: _Loaded, kind: str,
                   detail: str) -> ApplyOutput:
    async with await _session(deps, inp.user_id) as session:
        await _supersede(session, inp.application_id, ("manual_action",))
        approval = _approval(inp, "manual_action", {"blocker": kind, "detail": detail,
                                                    "url": data.apply_url},
                             hashlib.sha256(f"{kind}:{data.apply_url}".encode()).hexdigest())
        session.add(approval)
        notify(session, inp.user_id, "manual_action_needed", f"Action needed: {_title(data)}",
               detail, f"/applications/{inp.application_id}")
        await session.commit()
    return ApplyOutput(outcome="blocked", detail=detail, approval_request_id=approval.id)


async def _needs_input(deps: ApplyDeps, inp: ApplyInput, data: _Loaded, mapping: MappingResult,
                       digest: str, docs: dict[str, str]) -> ApplyOutput:
    questions = [e for e in mapping.escalations if e.required]
    async with await _session(deps, inp.user_id) as session:
        await _store_answers(session, inp, mapping, docs)
        await _supersede(session, inp.application_id, ("questions", "submission"))
        approval = _approval(inp, "questions", {
            "url": data.apply_url,
            "questions": [q.model_dump() for q in questions]}, digest)
        session.add(approval)
        notify(session, inp.user_id, "questions_needed",
               f"{len(questions)} question{'s' if len(questions) != 1 else ''} need your "
               f"answer: {_title(data)}",
               "Answer once under Application answers: it is saved for every future "
               "application, and this one continues on its own.", "/answers")
        await session.commit()
    return ApplyOutput(outcome="needs_input", detail=f"{len(questions)} required questions "
                       "need your answer", escalations=questions, preview_hash=digest,
                       approval_request_id=approval.id)


async def _preview(deps: ApplyDeps, inp: ApplyInput, data: _Loaded, mapping: MappingResult,
                   digest: str, docs: dict[str, str], shot_key: str) -> ApplyOutput:
    async with await _session(deps, inp.user_id) as session:
        rows = await _store_answers(session, inp, mapping, docs)
        await _supersede(session, inp.application_id, ("questions", "submission"))
        approval = _approval(inp, "submission", {
            "url": data.apply_url, "fields": rows, "skipped_optional": mapping.skipped_optional,
            "screenshot_key": shot_key}, digest)
        session.add(approval)
        app = await apps.get(session, inp.user_id, inp.application_id)
        if data.mode == AutomationMode.ASSISTED or data.needs_review:
            await apps.transition(session, app, S.PENDING_APPROVAL, ACTOR,
                                  {"kind": "submission", "preview_hash": digest})
            notify(session, inp.user_id, "approval_needed", f"Approve submission: {_title(data)}",
                   "The form is filled. Check every answer before it is submitted.",
                   f"/applications/{inp.application_id}")
        await session.commit()
    return ApplyOutput(outcome="preview_ready", detail="Form filled and ready for review",
                       preview_hash=digest, approval_request_id=approval.id,
                       needs_review=data.needs_review)


async def _changed(deps: ApplyDeps, inp: ApplyInput) -> ApplyOutput:
    async with await _session(deps, inp.user_id) as session:
        await _supersede(session, inp.application_id, ("submission",))
        await session.commit()
    return ApplyOutput(outcome="changed", detail="The form or your answers changed since you "
                       "approved the preview. Prepare and approve it again.")


async def _submit(deps: ApplyDeps, inp: ApplyInput, data: _Loaded, adapter: ATSAdapter,
                  page: Any, digest: str, shot_key: str, rec: Any) -> ApplyOutput:
    async with await _session(deps, inp.user_id) as session:
        # One submitter per user at a time, and one per application: the advisory lock
        # serialises the limit check across this user's workers, and the row lock makes a
        # second run that read READY_TO_SUBMIT earlier wait here and then see SUBMITTING.
        await session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
                              {"k": f"submit:{inp.user_id}"})
        app = await session.scalar(
            select(Application).where(Application.id == inp.application_id,
                                      Application.user_id == inp.user_id)
            .with_for_update().execution_options(populate_existing=True))
        if app is None or app.status != S.READY_TO_SUBMIT:
            return ApplyOutput(outcome="not_allowed",
                               detail=f"Application is {app.status if app else 'gone'}")
        # The user may have paused automation or left autonomous mode while the form was
        # being filled: read the switches again right before the click.
        prefs = await session.get(UserPreferences, inp.user_id, populate_existing=True)
        if prefs is None or prefs.automation_paused:
            rec.log("Automation was paused while the form was filled; not submitting",
                    level="warning")
            return ApplyOutput(outcome="not_allowed", detail="Automation is paused")
        if prefs.automation_mode == AutomationMode.RESEARCH_ONLY:
            return ApplyOutput(outcome="not_allowed",
                               detail="Research-only mode never submits applications")
        limit_problem = await _limit_problem(session, inp.user_id, inp.application_id,
                                             prefs.daily_application_limit,
                                             prefs.total_application_limit)
        if limit_problem:
            return ApplyOutput(outcome="limit_reached", detail=limit_problem)
        await apps.transition(session, app, S.SUBMITTING, ACTOR,
                              {"preview_hash": digest, "url": data.apply_url,
                               "screenshot_key": shot_key})
        await session.commit()  # durable BEFORE the click: a crash now is never retried blindly

    try:
        return await _click_and_record(deps, inp, data, adapter, page, digest, rec)
    except Exception as exc:  # anything after the commit: the click may have gone through
        log.warning("application.after_click_failed", application_id=str(inp.application_id),
                    error=type(exc).__name__)
        rec.log("Something failed after the submit click; the result is unknown",
                level="error", error=type(exc).__name__)
        return ApplyOutput(outcome="uncertain", detail=(
            f"Something failed after the submit click ({type(exc).__name__}). The application "
            "may have been sent, so it will not be submitted again until it is verified."))


async def _click_and_record(deps: ApplyDeps, inp: ApplyInput, data: _Loaded,
                            adapter: ATSAdapter, page: Any, digest: str,
                            rec: Any) -> ApplyOutput:
    settings = get_settings()

    status_code: int | None = None
    confirmation = None
    error: str | None = None
    limit = settings.submit_timeout_seconds

    form_host = urlparse(page.url).hostname
    pattern = getattr(adapter, "submit_request", None)
    posted: list[str] = []  # POSTs to the employer's site during the click that could be it

    def on_request(req: Any) -> None:
        # Anything that could be the submission: with a known submission request, only that.
        if req.method == "POST" and urlparse(req.url).hostname == form_host and (
                pattern is None or pattern.search(req.url)):
            posted.append(req.url)

    def is_submission(r: Any) -> bool:
        # Only a POST to the form's own site counts: CAPTCHA providers and analytics post to
        # other hosts. Single-page apps also post other things to their own host (telemetry,
        # autosave); when the adapter knows its submission request, wait for that one.
        return bool(r.request.method == "POST" and urlparse(r.url).hostname == form_host
                    and (pattern is None or pattern.search(r.url)))

    # What the page already shows, so only the site's answer to the click is read as one.
    before = await adapter.snapshot(page)

    async def click_and_read() -> tuple[int, Any]:
        async with page.expect_response(is_submission, timeout=limit * 1000) as resp:
            await adapter.submit(page)
        code = (await resp.value).status
        await page.wait_for_load_state("domcontentloaded", timeout=limit * 1000)
        return code, await adapter.read_confirmation(page, before)

    page.on("request", on_request)
    try:
        # One overall deadline: a click can block while the site is slow to answer.
        status_code, confirmation = await asyncio.wait_for(click_and_read(), timeout=limit)
    except Exception as exc:  # timeout or crash after the click: outcome unknown
        error = type(exc).__name__ or "Timeout"
    finally:
        with contextlib.suppress(Exception):
            page.remove_listener("request", on_request)

    if not (confirmation and confirmation.confirmed):
        # A CAPTCHA challenge instead of a confirmation (an invisible check that wanted
        # more). Only when nothing at all was posted to the employer's site is it certain
        # that nothing was sent: then hand it to the user. Otherwise it stays uncertain.
        challenge = None
        with contextlib.suppress(Exception):  # a page still loading answers nothing: skip
            challenge = await asyncio.wait_for(adapter.detect_challenge(page), timeout=2)
        # The site refusing this browser outright ("please use a different browser") is its
        # answer to the click: the form was not taken, whatever was posted. It is never
        # retried here; the user finishes it in their own Chrome with the extension.
        refused = challenge is not None and challenge.kind == "browser_refused"
        if challenge and (not posted or refused):
            async with await _session(deps, inp.user_id) as session:
                app = await apps.get(session, inp.user_id, inp.application_id)
                await apps.transition(session, app, S.READY_TO_SUBMIT, ACTOR, {
                    "reason": "site refused the automated browser" if refused
                    else "captcha challenge after submit click"})
                await session.commit()
            rec.log("The site refused the automated browser; handed to the user" if refused
                    else "The site asked for a CAPTCHA; nothing was sent", level="warning")
            return await _blocked(deps, inp, data, challenge.kind, challenge.detail)

    async with await _session(deps, inp.user_id) as session:
        app = await apps.get(session, inp.user_id, inp.application_id)
        if confirmation and confirmation.confirmed:
            info = {"reference": confirmation.reference, "url": confirmation.url,
                    "confirmed_at": datetime.now(UTC).isoformat(), "method": "confirmation_page"}
            app.confirmation = info
            await apps.transition(session, app, S.APPLIED, ACTOR, info)
            notify(session, inp.user_id, "applied", f"Applied: {_title(data)}",
                   f"Confirmation {confirmation.reference or 'received'}.",
                   f"/applications/{inp.application_id}")
            rec.log(f"Submitted; confirmation {confirmation.reference}")
            await session.commit()
            return ApplyOutput(outcome="applied", detail="Application submitted",
                               confirmation=info, preview_hash=digest)
        # The site's own error message, newly on screen after the answer (single-page apps
        # reply 200 with an error), means the form was not accepted. A bare 4xx counts only
        # when it answers the adapter's known submission request: without one, the POST
        # seen may have been telemetry or autosave while the real one went through.
        rejected = confirmation is not None and confirmation.rejected
        if status_code is not None and (rejected or (
                pattern is not None and 400 <= status_code < 500)):
            detail = (confirmation.error if confirmation else None) or f"HTTP {status_code}"
            await apps.transition(session, app, S.FAILED, ACTOR,
                                  {"http_status": status_code, "error": detail[:300]})
            notify(session, inp.user_id, "application_failed", f"Submission rejected: "
                   f"{_title(data)}", detail[:300], f"/applications/{inp.application_id}")
            rec.log("The site rejected the submission", level="warning", status=status_code)
            await session.commit()
            return ApplyOutput(outcome="failed", detail=f"The site rejected the form: {detail}")
        reason = error or (f"HTTP {status_code}" if status_code else "no confirmation shown")
        await apps.transition(session, app, S.SUBMISSION_UNCERTAIN, ACTOR, {"reason": reason})
        await session.commit()
    rec.log("Submission result unknown; checking with the ATS", level="warning", reason=reason)
    check = await adapter.check_status(data.apply_url, data.ctx.email or "")
    # Only a definite server answer (an error response) lets an immediate "no record" release
    # the application. After a timeout or crash the site may still be processing it.
    resolved = await apply_status_check(deps, inp.user_id, inp.application_id, check,
                                        allow_negative=status_code is not None)
    if resolved == S.APPLIED:
        return ApplyOutput(outcome="applied", detail="Submission confirmed by status check",
                           confirmation={"reference": check.reference})
    if resolved == S.READY_TO_SUBMIT:
        return ApplyOutput(outcome="failed", detail=f"The submission did not go through "
                           f"({reason}); the ATS confirmed it has no record. Safe to retry.")
    return ApplyOutput(outcome="uncertain", detail=f"Submission result unknown ({reason}). "
                       f"{check.detail}. It will not be resubmitted until verified.")


async def apply_status_check(deps: ApplyDeps, user_id: uuid.UUID, app_id: uuid.UUID,
                             check: StatusCheck, *, allow_negative: bool,
                             notify_unknown: bool = True) -> str:
    """Resolve an uncertain submission from a status check. Returns the resulting status."""
    async with await _session(deps, user_id) as session:
        app = await apps.get(session, user_id, app_id)
        if app.status != S.SUBMISSION_UNCERTAIN:
            return str(app.status)
        if check.submitted is True:
            info = {"reference": check.reference, "confirmed_at": datetime.now(UTC).isoformat(),
                    "method": "status_check"}
            app.confirmation = info
            await apps.transition(session, app, S.APPLIED, ACTOR, info)
            notify(session, user_id, "applied", "Application confirmed",
                   f"Confirmation {check.reference or 'found'}.", f"/applications/{app_id}")
        elif check.submitted is False and allow_negative:
            await apps.transition(session, app, S.READY_TO_SUBMIT, ACTOR,
                                  {"reason": "status check found no application",
                                   "detail": check.detail})
        elif notify_unknown:
            notify(session, user_id, "submission_uncertain", "Please confirm a submission",
                   check.detail, f"/applications/{app_id}")
        await session.commit()
        return str(app.status)


async def verify_submission(deps: ApplyDeps, user_id: uuid.UUID, app_id: uuid.UUID, *,
                            notify_unknown: bool = True) -> str:
    async with await _session(deps, user_id) as session:
        app = await apps.get(session, user_id, app_id)
        if app.status != S.SUBMISSION_UNCERTAIN:
            return str(app.status)
        job = await session.get(JobPosting, app.job_posting_id)
        email = (await session.get(UserProfile, user_id))
        last = await session.scalar(
            select(ApplicationEvent.created_at).where(
                ApplicationEvent.application_id == app_id,
                ApplicationEvent.to_status == S.SUBMISSION_UNCERTAIN)
            .order_by(ApplicationEvent.created_at.desc()))
        since = datetime.now(UTC) - last if last else None
        url = job.apply_url if job else None
        contact = email.contact_email if email else None
    adapter = adapter_for(url) if url else None
    if adapter is None or not url:
        return str(S.SUBMISSION_UNCERTAIN)
    check = await adapter.check_status(url, contact or "")
    return await apply_status_check(deps, user_id, app_id, check,
                                    allow_negative=since is not None and since > UNCERTAIN_GRACE,
                                    notify_unknown=notify_unknown)
