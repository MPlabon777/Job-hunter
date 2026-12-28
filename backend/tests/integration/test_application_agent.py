"""Application Automation agent against the mock ATS in a real headless browser."""

import asyncio
import socket
import threading
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
import uvicorn
from playwright.async_api import Page

from app.api.deps import get_browser_factory
from app.automation.adapters.mock_ats import MockATSAdapter
from app.core.config import get_settings
from app.db.session import get_sessionmaker
from app.services.discovery import run_discovery
from app.services.storage import get_storage
from app.sources.mock import MockAdapter
from mock_sites import ats as mock_ats
from tests.integration.agent_helpers import ready_user

DESCRIPTION = ("<p>Own Playwright and Selenium automation in Python, API tests with Postman, "
               "and CI/CD in GitHub Actions for a payments platform.</p><ul><li>4+ years of "
               "test automation</li><li>SQL</li></ul>")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="session")
def ats_url() -> Iterator[str]:
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(mock_ats.app, host="127.0.0.1", port=port,
                                           log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture(autouse=True)
def reset_ats() -> None:
    mock_ats.SUBMISSIONS.clear()


def _job(job_id: str, title: str = "Senior SDET") -> dict[str, Any]:
    return {"id": job_id, "company": "Northwind Payments", "token": "northwind", "title": title,
            "location": "Remote", "employment": "Full-time", "salary": [120000, 150000],
            "hours_ago": 3, "description": DESCRIPTION}


async def _user_with_job(client: httpx.AsyncClient, ats_url: str, job_id: str,
                         mode: str = "assisted", email: str = "jane@example.com",
                         answers: bool = True) -> dict[str, Any]:
    auth = await ready_user(client, email=email, search=False)
    h = auth["headers"]
    if answers:
        for key, q, a in (("work_authorization", "Are you authorized to work in the US?", "Yes"),
                          ("requires_sponsorship", "Do you require visa sponsorship?", "No")):
            r = await client.put("/api/v1/profile/answers", headers=h, json={
                "question_key": key, "question_text": q, "answer": a, "reuse_allowed": True})
            assert r.status_code == 200, r.text
    body: dict[str, Any] = {"automation_mode": mode}
    if mode == "autonomous":
        body["current_password"] = "correct horse battery"
    assert (await client.put("/api/v1/automation", headers=h, json=body)).status_code == 200
    async with get_sessionmaker()() as session:
        await run_discovery(session, uuid.UUID(auth["user_id"]),
                            {"mock": MockAdapter(ats_url, jobs=[_job(job_id)])})
        await session.commit()
    jobs = (await client.get("/api/v1/jobs", headers=h)).json()
    auth["job"] = next(j for j in jobs if j["apply_url"].endswith(job_id))
    return auth


async def _to_documents_approved(client: httpx.AsyncClient, auth: dict[str, Any]) -> dict:  # type: ignore[type-arg]
    h = auth["headers"]
    r = await client.post(f"/api/v1/jobs/{auth['job']['id']}/applications", headers=h,
                          json={"use_llm": False, "force": True})
    app = r.json()["application"]
    r = await client.post(f"/api/v1/applications/{app['id']}/documents/decision", headers=h,
                          json={"approved": True})
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


async def test_assisted_fill_preview_approve_submit(client: httpx.AsyncClient,
                                                    ats_url: str) -> None:
    auth = await _user_with_job(client, ats_url, "nw-1")
    h = auth["headers"]
    out = await _to_documents_approved(client, auth)
    assert out["status"] == "awaiting_submission_approval", out
    assert out["steps"][-2:] == ["document_approval", "fill_preview"]
    app_id = out["application"]["id"]
    assert out["application"]["status"] == "pending_approval"
    assert mock_ats.SUBMISSIONS == []  # nothing sent before approval

    answers = {a["field_label"]: a for a in (await client.get(
        f"/api/v1/applications/{app_id}/answers", headers=h)).json()}
    assert answers["First name"]["answer"] == "Jane" and answers["First name"]["source"] == "profile"
    assert answers["Email"]["answer"] == "jane.tester@example.com"
    assert answers["Resume/CV"]["answer"].startswith("resume_version:")
    assert answers["Cover letter"]["answer"].startswith("cover_letter:")
    assert answers["Are you legally authorized to work in the United States?"]["answer"] == "Yes"
    sponsorship = "Will you now or in the future require sponsorship for employment visa status?"
    assert answers[sponsorship]["answer"] == "No"
    # No saved answer: the user asked for general answers. Demographics take the form's own
    # decline option (never a guess), salary is open to discussion.
    assert answers["Gender"]["answer"] == "I don't wish to answer"
    assert answers["Gender"]["source"] == "general_answer" and answers["Gender"]["sensitive"]
    assert answers["What are your salary expectations?"]["answer"] == "Open to discussion"
    png = await client.get(f"/api/v1/applications/{app_id}/preview.png", headers=h)
    assert png.status_code == 200 and png.content[:4] == b"\x89PNG"

    r = await client.post(f"/api/v1/applications/{app_id}/submission/decision", headers=h,
                          json={"approved": True})
    assert r.status_code == 200, r.text
    done = r.json()
    assert done["status"] == "completed" and done["application"]["status"] == "applied"
    conf = done["application"]["confirmation"]
    assert conf["reference"].startswith("MOCK-") and conf["method"] == "confirmation_page"
    assert len(mock_ats.SUBMISSIONS) == 1
    sub = mock_ats.SUBMISSIONS[0]
    assert sub["fields"]["first_name"] == "Jane" and sub["fields"]["q_sponsorship"] == "No"
    assert sub["files"]["resume"] == "Jane_QTester_Resume.docx"  # last name parsed as "Q Tester"
    assert sub["fields"]["eeo_gender"] == "I don't wish to answer"

    # Duplicate prevention: the application cannot be submitted again.
    again = (await client.post(f"/api/v1/applications/{app_id}/submission", headers=h)).json()
    assert again["status"] == "halted" and "applied" in again["halt_reason"]
    r = await client.post(f"/api/v1/jobs/{auth['job']['id']}/applications", headers=h,
                          json={"use_llm": False, "force": True})
    assert r.json()["status"] == "halted"
    assert len(mock_ats.SUBMISSIONS) == 1
    events = (await client.get(f"/api/v1/applications/{app_id}", headers=h)).json()["events"]
    assert [e["to_status"] for e in events][-4:] == [
        "pending_approval", "ready_to_submit", "submitting", "applied"]
    notes = (await client.get("/api/v1/notifications", headers=h)).json()
    assert any(n["type"] == "applied" for n in notes)


async def test_autonomous_mode_submits_after_document_approval(client: httpx.AsyncClient,
                                                               ats_url: str) -> None:
    auth = await _user_with_job(client, ats_url, "nw-2", mode="autonomous")
    out = await _to_documents_approved(client, auth)
    assert out["steps"][-3:] == ["document_approval", "fill_preview", "submit"]
    assert out["application"]["status"] == "applied"
    assert len(mock_ats.SUBMISSIONS) == 1


async def test_research_only_never_opens_a_form(client: httpx.AsyncClient, ats_url: str) -> None:
    auth = await _user_with_job(client, ats_url, "nw-3", mode="research_only")
    out = await _to_documents_approved(client, auth)
    assert out["application"]["status"] == "materials_prepared"
    assert "fill_preview" not in out["steps"]
    r = await client.post(f"/api/v1/applications/{out['application']['id']}/submission",
                          headers=auth["headers"])
    assert r.json()["status"] == "halted"
    assert mock_ats.SUBMISSIONS == []


async def test_captcha_stops_and_asks_the_user(client: httpx.AsyncClient, ats_url: str) -> None:
    auth = await _user_with_job(client, ats_url, "captcha-1", mode="autonomous")
    out = await _to_documents_approved(client, auth)
    assert out["status"] == "halted" and "CAPTCHA" in out["halt_reason"]
    assert out["application"]["status"] == "ready_to_submit"
    detail = (await client.get(f"/api/v1/applications/{out['application']['id']}",
                               headers=auth["headers"])).json()
    assert detail["approvals"][0]["kind"] == "manual_action"
    assert mock_ats.SUBMISSIONS == []


async def test_browser_refusal_hands_the_job_to_the_user(client: httpx.AsyncClient,
                                                       ats_url: str) -> None:
    auth = await _user_with_job(client, ats_url, "refuse-1", mode="autonomous")
    out = await _to_documents_approved(client, auth)
    # The site answered the click with "use a different browser": not applied, not retried,
    # and handed to the user's own Chrome.
    assert out["status"] == "halted"
    assert "different browser" in out["halt_reason"]
    assert "your own Chrome" in out["halt_reason"]
    assert out["application"]["status"] == "ready_to_submit"
    detail = (await client.get(f"/api/v1/applications/{out['application']['id']}",
                               headers=auth["headers"])).json()
    approval = detail["approvals"][0]
    assert approval["kind"] == "manual_action"
    assert approval["payload_snapshot"]["blocker"] == "browser_refused"
    assert approval["payload_snapshot"]["url"].endswith("/jobs/refuse-1")
    statuses = [e["to_status"] for e in detail["events"]]
    assert statuses[-2:] == ["submitting", "ready_to_submit"]
    assert "applied" not in statuses and "submission_uncertain" not in statuses
    assert mock_ats.SUBMISSIONS == []


async def test_unknown_required_question_is_escalated(client: httpx.AsyncClient,
                                                      ats_url: str) -> None:
    auth = await _user_with_job(client, ats_url, "custom-1", mode="autonomous")
    h = auth["headers"]
    out = await _to_documents_approved(client, auth)
    assert out["status"] == "halted" and "need your answer" in out["halt_reason"]
    app_id = out["application"]["id"]
    detail = (await client.get(f"/api/v1/applications/{app_id}", headers=h)).json()
    questions = detail["approvals"][0]["payload_snapshot"]["questions"]
    assert [q["label"] for q in questions] == [
        "Describe a time you designed a Kafka consumer test harness."]
    assert mock_ats.SUBMISSIONS == []

    await client.put("/api/v1/profile/answers", headers=h, json={
        "question_key": "kafka_harness",
        "question_text": "Describe a time you designed a Kafka consumer test harness.",
        "answer": "I have not designed one; I have tested REST and event APIs with Postman.",
        "reuse_allowed": True})
    out = (await client.post(f"/api/v1/applications/{app_id}/submission", headers=h)).json()
    assert out["application"]["status"] == "applied"
    assert mock_ats.SUBMISSIONS[0]["fields"]["q_custom"].startswith("I have not designed one")


async def test_server_error_is_verified_before_any_retry(client: httpx.AsyncClient,
                                                         ats_url: str) -> None:
    auth = await _user_with_job(client, ats_url, "error-1", mode="autonomous")
    out = await _to_documents_approved(client, auth)
    # 500 after the click: the status check found no application, so it is safe to retry.
    assert out["application"]["status"] == "ready_to_submit"
    assert "no record" in out["halt_reason"]
    events = (await client.get(f"/api/v1/applications/{out['application']['id']}",
                               headers=auth["headers"])).json()["events"]
    assert "no record" in events[-1]["evidence"]["stopped"]  # why it stopped, for the timeline
    changes = [e["to_status"] for e in events if e["from_status"] != e["to_status"]]
    assert changes[-3:] == ["submitting", "submission_uncertain", "ready_to_submit"]


async def test_lost_response_stays_uncertain_until_verified(
    client: httpx.AsyncClient, ats_url: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "submit_timeout_seconds", 2.0)
    auth = await _user_with_job(client, ats_url, "slow-1", mode="autonomous")
    h = auth["headers"]
    out = await _to_documents_approved(client, auth)
    app_id = out["application"]["id"]
    assert out["application"]["status"] == "submission_uncertain", out
    # No second attempt while uncertain.
    again = (await client.post(f"/api/v1/applications/{app_id}/submission", headers=h)).json()
    assert again["status"] == "halted"
    await asyncio.sleep(7)  # the mock ATS finishes recording the slow submission
    r = await client.post(f"/api/v1/applications/{app_id}/verify-submission", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "applied"
    assert r.json()["confirmation"]["method"] == "status_check"
    assert len(mock_ats.SUBMISSIONS) == 1


async def test_crash_after_click_is_uncertain_not_retried(
    client: httpx.AsyncClient, ats_url: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def boom(self: MockATSAdapter, page: Page) -> None:
        raise RuntimeError("browser crashed")

    monkeypatch.setattr(MockATSAdapter, "submit", boom)
    auth = await _user_with_job(client, ats_url, "nw-4", mode="autonomous")
    out = await _to_documents_approved(client, auth)
    # The crash came after SUBMITTING was recorded. With no answer from the site, an
    # immediate "no record" is not trusted: it stays uncertain until verified or confirmed.
    app_id = out["application"]["id"]
    h = auth["headers"]
    assert out["application"]["status"] == "submission_uncertain"
    r = await client.post(f"/api/v1/applications/{app_id}/verify-submission", headers=h)
    assert r.json()["status"] == "submission_uncertain"  # still inside the grace period
    again = (await client.post(f"/api/v1/applications/{app_id}/submission", headers=h)).json()
    assert again["status"] == "halted"
    r = await client.post(f"/api/v1/applications/{app_id}/not-submitted", headers=h)
    assert r.json()["status"] == "ready_to_submit"  # the user confirmed it did not go through
    assert mock_ats.SUBMISSIONS == []


async def test_browser_failure_before_submit_changes_nothing(client: httpx.AsyncClient,
                                                             ats_url: str) -> None:
    @asynccontextmanager
    async def broken() -> AsyncIterator[Page]:
        raise RuntimeError("chromium failed to start")
        yield  # pragma: no cover

    from app.main import app as fastapi_app
    fastapi_app.dependency_overrides[get_browser_factory] = lambda: broken
    auth = await _user_with_job(client, ats_url, "nw-5", mode="autonomous")
    out = await _to_documents_approved(client, auth)
    assert out["status"] == "halted" and "Nothing was submitted" in out["halt_reason"]
    assert out["application"]["status"] == "ready_to_submit"
    fastapi_app.dependency_overrides.pop(get_browser_factory)
    retry = (await client.post(f"/api/v1/applications/{out['application']['id']}/submission",
                               headers=auth["headers"])).json()
    assert retry["application"]["status"] == "applied"


async def test_changed_answers_invalidate_the_approved_preview(client: httpx.AsyncClient,
                                                                ats_url: str) -> None:
    auth = await _user_with_job(client, ats_url, "nw-6")
    h = auth["headers"]
    out = await _to_documents_approved(client, auth)
    app_id = out["application"]["id"]
    await client.patch("/api/v1/profile", headers=h, json={"phone": "+1 512 555 0199"})
    done = (await client.post(f"/api/v1/applications/{app_id}/submission/decision", headers=h,
                              json={"approved": True})).json()
    assert done["status"] == "halted" and "changed" in done["halt_reason"]
    assert done["application"]["status"] == "ready_to_submit"
    assert mock_ats.SUBMISSIONS == []


async def test_real_employer_hosts_are_refused_while_live_is_off(
    client: httpx.AsyncClient, ats_url: str,
) -> None:
    auth = await _user_with_job(client, "https://boards.greenhouse.io/acme", "nw-7",
                                mode="autonomous")
    out = await _to_documents_approved(client, auth)
    assert out["status"] == "halted" and "Live submission" in out["halt_reason"]
    assert out["application"]["status"] == "ready_to_submit"


async def test_pause_and_daily_limit(client: httpx.AsyncClient, ats_url: str) -> None:
    auth = await _user_with_job(client, ats_url, "nw-8", mode="autonomous")
    h = auth["headers"]
    await client.put("/api/v1/automation", headers=h, json={"daily_application_limit": 0})
    out = await _to_documents_approved(client, auth)
    assert out["status"] == "halted" and "Daily application limit" in out["halt_reason"]
    app_id = out["application"]["id"]
    await client.put("/api/v1/automation", headers=h, json={"daily_application_limit": 5})
    await client.post("/api/v1/automation/pause", headers=h)
    out = (await client.post(f"/api/v1/applications/{app_id}/submission", headers=h)).json()
    assert out["status"] == "halted" and out["halt_reason"] == "Automation is paused"
    assert mock_ats.SUBMISSIONS == []


async def test_concurrent_submissions_cannot_double_submit(client: httpx.AsyncClient,
                                                           ats_url: str) -> None:
    auth = await _user_with_job(client, ats_url, "nw-9", mode="autonomous")
    h = auth["headers"]
    r = await client.post(f"/api/v1/jobs/{auth['job']['id']}/applications", headers=h,
                          json={"use_llm": False, "force": True})
    app_id = r.json()["application"]["id"]
    await client.post("/api/v1/automation/pause", headers=h)
    out = (await client.post(f"/api/v1/applications/{app_id}/documents/decision", headers=h,
                             json={"approved": True})).json()
    assert out["application"]["status"] == "ready_to_submit"  # paused: stopped before the form
    await client.post("/api/v1/automation/resume", headers=h)
    results = await asyncio.gather(
        *[client.post(f"/api/v1/applications/{app_id}/submission", headers=h) for _ in range(3)])
    statuses = sorted(r.status_code for r in results)
    assert statuses.count(200) >= 1 and set(statuses) <= {200, 409}
    assert len(mock_ats.SUBMISSIONS) == 1
    final = (await client.get(f"/api/v1/applications/{app_id}", headers=h)).json()
    assert final["status"] == "applied"


async def test_other_users_cannot_submit(client: httpx.AsyncClient, ats_url: str) -> None:
    auth = await _user_with_job(client, ats_url, "nw-10")
    out = await _to_documents_approved(client, auth)
    other = await ready_user(client, email="bob@example.com", search=False)
    app_id = out["application"]["id"]
    for path in ("submission", "submission/decision", "verify-submission", "answers"):
        method = "GET" if path == "answers" else "POST"
        r = await client.request(method, f"/api/v1/applications/{app_id}/{path}",
                                 headers=other["headers"], json={"approved": True})
        assert r.status_code == 404, path
    assert mock_ats.SUBMISSIONS == []


# --- Phase 7: automatic approval policy and recovery ---------------------------------------

def _apply_deps() -> Any:
    from app.agents.application.agent import ApplyDeps
    from app.services.storage import get_storage

    return ApplyDeps(sessionmaker=get_sessionmaker(), storage=get_storage())


def _as_user(conn: Any, user_id: str) -> None:
    conn.execute("SELECT set_config('app.user_id', %s, false)", (str(user_id),))


async def test_autonomous_auto_approval_runs_end_to_end(client: httpx.AsyncClient,
                                                        ats_url: str, owner_conn: Any) -> None:
    auth = await _user_with_job(client, ats_url, "nw-10", mode="autonomous")
    h = auth["headers"]
    r = await client.put("/api/v1/automation", headers=h, json={
        "auto_approve_documents": True, "current_password": "correct horse battery"})
    assert r.status_code == 200 and r.json()["auto_approve_documents"] is True
    r = await client.post(f"/api/v1/jobs/{auth['job']['id']}/applications", headers=h,
                          json={"use_llm": False})
    out = r.json()
    assert out["status"] == "completed", out
    assert out["steps"][-4:] == ["cover_letter", "document_approval", "fill_preview", "submit"]
    assert out["application"]["status"] == "applied"
    assert len(mock_ats.SUBMISSIONS) == 1
    _as_user(owner_conn, auth["user_id"])
    actors = {row[0] for row in owner_conn.execute(
        "SELECT actor FROM application_events WHERE to_status = 'ready_to_submit' "
        "AND application_id = %s", (out["application"]["id"],))}
    assert actors == {"auto_policy"}
    notes = (await client.get("/api/v1/notifications", headers=h)).json()
    assert not any(n["type"] == "approval_needed" for n in notes)  # nothing to ask


async def test_paused_autonomous_auto_approval_still_asks(client: httpx.AsyncClient,
                                                          ats_url: str) -> None:
    auth = await _user_with_job(client, ats_url, "nw-11", mode="autonomous")
    h = auth["headers"]
    await client.put("/api/v1/automation", headers=h, json={
        "auto_approve_documents": True, "current_password": "correct horse battery"})
    await client.post("/api/v1/automation/pause", headers=h)
    r = await client.post(f"/api/v1/jobs/{auth['job']['id']}/applications", headers=h,
                          json={"use_llm": False})
    assert r.json()["status"] == "halted"  # paused: nothing runs at all
    assert mock_ats.SUBMISSIONS == []


async def test_sweep_resolves_crashed_submission_after_grace(
    client: httpx.AsyncClient, ats_url: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import timedelta

    from app.agents.application import agent as application_agent
    from app.agents.tracking import agent as tracking

    async def boom(self: MockATSAdapter, page: Page) -> None:
        raise RuntimeError("browser crashed")

    monkeypatch.setattr(MockATSAdapter, "submit", boom)
    auth = await _user_with_job(client, ats_url, "nw-12", mode="autonomous")
    out = await _to_documents_approved(client, auth)
    app_id = out["application"]["id"]
    assert out["application"]["status"] == "submission_uncertain"
    uid = uuid.UUID(auth["user_id"])

    report = await tracking.sweep(_apply_deps(), uid)
    assert report.verified == {}  # inside the grace period nothing is decided
    monkeypatch.setattr(application_agent, "UNCERTAIN_GRACE", timedelta(0))
    report = await tracking.sweep(_apply_deps(), uid)
    # The ATS has no record and the grace period passed: safe to offer submission again.
    assert report.verified == {app_id: "ready_to_submit"}
    assert mock_ats.SUBMISSIONS == []


async def test_sweep_marks_interrupted_submission_uncertain_and_confirms_it(
    client: httpx.AsyncClient, ats_url: str, owner_conn: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import timedelta

    from app.agents.application import agent as application_agent
    from app.agents.tracking import agent as tracking

    auth = await _user_with_job(client, ats_url, "nw-13", mode="autonomous")
    out = await _to_documents_approved(client, auth)
    app_id = out["application"]["id"]
    assert out["application"]["status"] == "applied"
    # Simulate a worker that died right after clicking submit: the ATS has the application,
    # but our record is stuck in SUBMITTING with an expired lock.
    _as_user(owner_conn, auth["user_id"])
    owner_conn.execute(
        "UPDATE applications SET status = 'submitting', submitted_at = NULL, "
        "updated_at = now() - interval '1 hour', locked_by = 'orchestrator:dead', "
        "locked_until = now() - interval '5 minutes' WHERE id = %s", (app_id,))
    uid = uuid.UUID(auth["user_id"])
    report = await tracking.sweep(_apply_deps(), uid)
    assert [str(a) for a in report.stale_submissions] == [app_id]
    h = auth["headers"]
    app = (await client.get(f"/api/v1/applications/{app_id}", headers=h)).json()
    assert app["status"] == "submission_uncertain"  # never assumed "not submitted"
    again = (await client.post(f"/api/v1/applications/{app_id}/submission", headers=h)).json()
    assert again["status"] == "halted"  # no resubmission while uncertain

    monkeypatch.setattr(application_agent, "UNCERTAIN_GRACE", timedelta(0))
    report = await tracking.sweep(_apply_deps(), uid)
    assert report.verified == {app_id: "applied"}  # the ATS confirmed it
    assert len(mock_ats.SUBMISSIONS) == 1


async def test_expired_submission_approval_cannot_be_used(client: httpx.AsyncClient,
                                                          ats_url: str) -> None:
    from datetime import UTC, datetime, timedelta

    from app.agents.tracking import agent as tracking

    auth = await _user_with_job(client, ats_url, "nw-14")
    h = auth["headers"]
    out = await _to_documents_approved(client, auth)
    app_id = out["application"]["id"]
    assert out["application"]["status"] == "pending_approval"
    later = datetime.now(UTC) + timedelta(hours=73)
    report = await tracking.sweep(_apply_deps(), uuid.UUID(auth["user_id"]), now=later)
    assert report.expired_approvals == 1
    assert [str(a) for a in report.reopened_for_submission] == [app_id]
    r = await client.post(f"/api/v1/applications/{app_id}/submission/decision", headers=h,
                          json={"approved": True})
    assert r.json()["status"] == "halted"
    assert mock_ats.SUBMISSIONS == []
    app = (await client.get(f"/api/v1/applications/{app_id}", headers=h)).json()
    assert app["status"] == "ready_to_submit"


async def test_application_runs_are_recorded_as_finished(client: httpx.AsyncClient,
                                                         ats_url: str,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    # Also runs the browser in slow motion, as a visible demo would (headless here).
    monkeypatch.setattr(get_settings(), "browser_slow_mo_ms", 20)
    auth = await _user_with_job(client, ats_url, "nw-15")
    h = auth["headers"]
    out = await _to_documents_approved(client, auth)
    assert out["status"] == "awaiting_submission_approval", out
    app_id = out["application"]["id"]
    r = await client.post(f"/api/v1/applications/{app_id}/submission/decision", headers=h,
                          json={"approved": True})
    assert r.json()["application"]["status"] == "applied"
    runs = (await client.get("/api/v1/agent-runs?agent=application", headers=h)).json()
    assert len(runs) == 2  # the form fill and the submission
    assert {run["status"] for run in runs} == {"succeeded"}
    assert all(run["finished_at"] for run in runs)


async def test_pause_while_the_form_is_filled_stops_before_the_click(
    client: httpx.AsyncClient, ats_url: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The pause switch is read again right before the submit click, not only at the start."""
    auth = await _user_with_job(client, ats_url, "nw-pause", mode="autonomous")
    h = auth["headers"]
    original = MockATSAdapter.fill

    async def fill_then_pause(self: MockATSAdapter, page: Page, filled: Any) -> list[str]:
        out = await original(self, page, filled)
        await client.post("/api/v1/automation/pause", headers=h)
        return out

    monkeypatch.setattr(MockATSAdapter, "fill", fill_then_pause)
    out = await _to_documents_approved(client, auth)
    assert out["status"] == "halted" and "paused" in out["halt_reason"].lower(), out
    assert out["application"]["status"] == "ready_to_submit"
    assert mock_ats.SUBMISSIONS == []


async def test_two_submit_runs_that_both_read_ready_submit_once(
    client: httpx.AsyncClient, ats_url: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two runs past the orchestrator lock (an expired lock, a second worker): the row lock
    taken before SUBMITTING lets only one of them click."""
    from app.agents.application import agent as application_agent

    auth = await _user_with_job(client, ats_url, "nw-race", mode="autonomous")
    h = auth["headers"]
    r = await client.post(f"/api/v1/jobs/{auth['job']['id']}/applications", headers=h,
                          json={"use_llm": False, "force": True})
    app_id = uuid.UUID(r.json()["application"]["id"])
    await client.post("/api/v1/automation/pause", headers=h)
    out = (await client.post(f"/api/v1/applications/{app_id}/documents/decision", headers=h,
                             json={"approved": True})).json()
    assert out["application"]["status"] == "ready_to_submit"
    await client.post("/api/v1/automation/resume", headers=h)

    # Both runs finish filling the form before either reaches the submit step.
    barrier = asyncio.Barrier(2)
    original = application_agent._submit

    async def submit_together(*args: Any, **kwargs: Any) -> Any:
        await barrier.wait()
        return await original(*args, **kwargs)

    monkeypatch.setattr(application_agent, "_submit", submit_together)
    deps = application_agent.ApplyDeps(sessionmaker=get_sessionmaker(), storage=get_storage(),
                                       browser=get_browser_factory())
    inp = application_agent.ApplyInput(user_id=uuid.UUID(auth["user_id"]),
                                       application_id=app_id, mode="submit")
    results = await asyncio.gather(application_agent.run(deps, inp),
                                   application_agent.run(deps, inp))
    assert sorted(r.outcome for r in results) == ["applied", "not_allowed"], results
    assert len(mock_ats.SUBMISSIONS) == 1


async def test_an_error_after_the_click_is_never_called_safe_to_retry(
    client: httpx.AsyncClient, ats_url: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.agents.application import agent as application_agent

    async def broken(*args: Any, **kwargs: Any) -> Any:
        raise KeyError("confirmation")

    monkeypatch.setattr(application_agent, "_click_and_record", broken)
    auth = await _user_with_job(client, ats_url, "nw-after", mode="autonomous")
    out = await _to_documents_approved(client, auth)
    assert "safe to retry" not in (out.get("halt_reason") or "").lower(), out
    assert out["application"]["status"] == "submitting"  # the sweep makes it uncertain


async def test_answer_once_in_the_inbox_and_waiting_applications_continue(
        client: httpx.AsyncClient, ats_url: str) -> None:
    """A question no saved answer covers stops the application and appears once in the
    inbox. Answering it there saves it for good and the application submits on its own;
    the next form that asks it is filled without asking."""
    auth = await _user_with_job(client, ats_url, "custom-10", mode="autonomous")
    h = auth["headers"]
    out = await _to_documents_approved(client, auth)
    assert out["status"] == "halted" and out["application"]["status"] == "ready_to_submit"
    app_id = out["application"]["id"]

    inbox = (await client.get("/api/v1/profile/questions", headers=h)).json()
    assert len(inbox) == 1
    q = inbox[0]
    assert q["question"] == "Describe a time you designed a Kafka consumer test harness."
    assert q["key"] is None and not q["always_ask"]
    assert [a["id"] for a in q["applications"]] == [app_id]

    r = await client.post("/api/v1/profile/questions/answer", headers=h, json={
        "question_id": q["id"], "answer": "I tested event APIs with Postman and pytest."})
    assert r.status_code == 200, r.text
    assert r.json()["resumed"] == [app_id]
    detail = (await client.get(f"/api/v1/applications/{app_id}", headers=h)).json()
    assert detail["status"] == "applied"
    assert mock_ats.SUBMISSIONS[0]["fields"]["q_custom"].startswith("I tested event APIs")
    assert (await client.get("/api/v1/profile/questions", headers=h)).json() == []

    # The next application that asks it is not stopped.
    async with get_sessionmaker()() as session:
        await run_discovery(session, uuid.UUID(auth["user_id"]),
                            {"mock": MockAdapter(ats_url, jobs=[_job("custom-11", "SDET II")])})
        await session.commit()
    jobs = (await client.get("/api/v1/jobs", headers=h)).json()
    auth["job"] = next(j for j in jobs if j["apply_url"].endswith("custom-11"))
    second = await _to_documents_approved(client, auth)
    assert second["application"]["status"] == "applied", second
    assert len(mock_ats.SUBMISSIONS) == 2


async def test_answer_profile_saves_once_and_resumes(client: httpx.AsyncClient,
                                                     ats_url: str) -> None:
    """Without work-authorization answers the form stops; saving the answer profile (as at
    sign-up) lets it continue without another step from the user."""
    auth = await _user_with_job(client, ats_url, "nw-20", mode="autonomous", answers=False)
    h = auth["headers"]
    profile = (await client.get("/api/v1/profile/answer-profile", headers=h)).json()
    keys = {q["key"]: q for q in profile["questions"]}
    assert profile["answered"] == 0 and profile["total"] == len(keys) >= 40
    assert keys["certify_true"]["suggestion"] == "Yes"
    assert keys["current_employer"]["suggestion"]  # from the verified work history
    assert keys["gender"]["suggestion"] is None  # self-identification is never suggested

    out = await _to_documents_approved(client, auth)
    assert out["status"] == "halted"
    app_id = out["application"]["id"]
    inbox = (await client.get("/api/v1/profile/questions", headers=h)).json()
    assert {q["key"] for q in inbox} == {"work_authorization", "requires_sponsorship"}

    r = await client.put("/api/v1/profile/answer-profile", headers=h, json={"answers": {
        "work_authorization": "Yes", "requires_sponsorship": "No", "gender": "",
        "relocation": "Yes"}})
    assert r.status_code == 200, r.text
    assert r.json()["resumed"] == [app_id]
    assert (await client.get(f"/api/v1/applications/{app_id}", headers=h)).json()[
        "status"] == "applied"
    saved = (await client.get("/api/v1/profile/answer-profile", headers=h)).json()
    assert saved["answered"] == 3

    bad = await client.put("/api/v1/profile/answer-profile", headers=h,
                           json={"answers": {"not_a_question": "x"}})
    assert bad.status_code == 422
