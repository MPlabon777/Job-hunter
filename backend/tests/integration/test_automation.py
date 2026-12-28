"""Phase 7: automation policy, auto-prepare, tracking/recovery, notifications, health,
login throttling, and account export/deletion."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.agents.application.agent import ApplyDeps
from app.agents.orchestrator import auto_prepare
from app.agents.tracking import agent as tracking
from app.core.config import get_settings
from app.db.session import get_sessionmaker, set_session_user
from app.services.email import OutgoingEmail
from app.services.notifications import build_digest, deliver_email, notify, send_digest
from app.services.storage import get_storage
from tests.conftest import register_and_login
from tests.integration.agent_helpers import ready_user

PASSWORD = "correct horse battery"


def _as_user(conn: Any, user_id: str) -> None:
    """Row-level security applies to the owner too (FORCE): act as this user."""
    conn.execute("SELECT set_config('app.user_id', %s, false)", (str(user_id),))


def _deps() -> ApplyDeps:
    return ApplyDeps(sessionmaker=get_sessionmaker(), storage=get_storage())


async def _set_automation(client: httpx.AsyncClient, h: dict[str, str], **body: Any) -> Any:
    r = await client.put("/api/v1/automation", headers=h, json=body)
    assert r.status_code == 200, r.text
    return r.json()


async def _prepare(client: httpx.AsyncClient, h: dict[str, str], job_id: str) -> dict[str, Any]:
    r = await client.post(f"/api/v1/jobs/{job_id}/applications", headers=h,
                          json={"use_llm": False})
    assert r.status_code in (200, 202), r.text
    return r.json()  # type: ignore[no-any-return]


# --- automation policy ---------------------------------------------------------------------

async def test_auto_approve_requires_password_and_autonomous_mode(
        client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    h = auth["headers"]
    state = (await client.get("/api/v1/automation", headers=h)).json()
    assert state["auto_prepare_applications"] is False  # everything off by default
    assert state["auto_approve_documents"] is False

    r = await client.put("/api/v1/automation", headers=h, json={"auto_approve_documents": True})
    assert r.status_code == 401
    # With the password but outside autonomous mode, the setting does not stick.
    state = await _set_automation(client, h, automation_mode="assisted",
                                  auto_approve_documents=True, current_password=PASSWORD)
    assert state["auto_approve_documents"] is False
    state = await _set_automation(client, h, automation_mode="autonomous",
                                  auto_approve_documents=True, current_password=PASSWORD)
    assert state["auto_approve_documents"] is True
    # Narrowing never needs the password; leaving autonomous mode clears auto-approval.
    state = await _set_automation(client, h, automation_mode="assisted")
    assert state["auto_approve_documents"] is False
    state = await _set_automation(client, h, auto_prepare_applications=True,
                                  max_auto_prepare_per_run=2)
    assert state["auto_prepare_applications"] is True and state["max_auto_prepare_per_run"] == 2


# --- auto-prepare --------------------------------------------------------------------------

async def test_auto_prepare_respects_opt_in_mode_and_limits(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h, uid = auth["headers"], uuid.UUID(auth["user_id"])

    async def picks() -> list[uuid.UUID]:
        async with get_sessionmaker()() as session:
            return await auto_prepare.candidates(session, uid)

    assert await picks() == []  # research-only and opted out
    await _set_automation(client, h, automation_mode="assisted")
    assert await picks() == []  # still opted out
    await _set_automation(client, h, auto_prepare_applications=True, max_auto_prepare_per_run=2)
    chosen = await picks()
    assert len(chosen) == 2
    # The best two of the jobs inside the rules; the 16-day-old one is listed, never picked.
    jobs = (await client.get("/api/v1/easy-apply", headers=h)).json()["matches"]
    best = [j["job_id"] for j in jobs]
    assert [str(c) for c in chosen] == best[:2]

    # A dismissed job is never picked; one that already has an application is skipped.
    r = await client.patch(f"/api/v1/jobs/{chosen[0]}/state", headers=h,
                           json={"state": "dismissed"})
    assert r.status_code == 200, r.text
    await _prepare(client, h, str(chosen[1]))
    again = await picks()
    assert chosen[0] not in again and chosen[1] not in again

    # Today's application limit caps the run (one application was started today).
    await _set_automation(client, h, daily_application_limit=1)
    assert await picks() == []
    await client.post("/api/v1/automation/pause", headers=h)
    await _set_automation(client, h, daily_application_limit=10)
    assert await picks() == []  # paused


async def test_scheduled_discovery_task_auto_prepares_in_the_worker(
        client: httpx.AsyncClient) -> None:
    from app.workers import tasks

    auth = await ready_user(client)
    h = auth["headers"]
    await _set_automation(client, h, automation_mode="assisted", auto_prepare_applications=True,
                          max_auto_prepare_per_run=1)
    # Run the Celery task the way a worker does (own thread, own event loop).
    result = await asyncio.to_thread(
        lambda: tasks.discover_for_user.apply(args=[auth["user_id"], "scheduled"]).get())
    assert len(result["auto_prepare"]) == 1
    apps = (await client.get("/api/v1/applications", headers=h)).json()
    assert len(apps) == 1
    assert apps[0]["job_posting_id"] == result["auto_prepare"][0]
    assert apps[0]["status"] == "pending_approval"  # waits for the user's document approval


# --- tracking agent ------------------------------------------------------------------------

async def test_tracking_closes_applications_for_closed_jobs(client: httpx.AsyncClient,
                                                            owner_conn: Any) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    job = next(iter(auth["jobs"].values()))
    out = await _prepare(client, h, job["id"])
    app_id = out["application"]["id"]
    owner_conn.execute("UPDATE job_postings SET status = 'closed' WHERE id = %s", (job["id"],))
    _as_user(owner_conn, auth["user_id"])
    assert owner_conn.execute("SELECT count(*) FROM approval_requests WHERE application_id = %s",
                              (app_id,)).fetchone()[0] == 1
    report = await tracking.sweep(_deps(), uuid.UUID(auth["user_id"]))
    assert [str(a) for a in report.closed_applications] == [app_id]
    app = (await client.get(f"/api/v1/applications/{app_id}", headers=h)).json()
    assert app["status"] == "closed"
    pending = owner_conn.execute(
        "SELECT count(*) FROM approval_requests WHERE application_id = %s AND status = 'pending'",
        (app_id,)).fetchone()[0]
    assert pending == 0
    notes = (await client.get("/api/v1/notifications", headers=h)).json()
    assert any(n["type"] == "applications_closed" for n in notes)
    # A second sweep finds nothing more to do.
    report = await tracking.sweep(_deps(), uuid.UUID(auth["user_id"]))
    assert report.closed_applications == []


async def test_tracking_fails_stuck_runs_and_releases_dead_locks(client: httpx.AsyncClient,
                                                                 owner_conn: Any) -> None:
    auth = await ready_user(client)
    h, uid = auth["headers"], auth["user_id"]
    job = next(iter(auth["jobs"].values()))
    app_id = (await _prepare(client, h, job["id"]))["application"]["id"]
    _as_user(owner_conn, uid)
    owner_conn.execute(
        "UPDATE agent_runs SET status = 'running', finished_at = NULL, "
        "started_at = now() - interval '2 hours' WHERE user_id = %s AND agent = 'search'", (uid,))
    owner_conn.execute(
        "UPDATE applications SET locked_by = 'orchestrator:dead', "
        "locked_until = now() - interval '1 minute' WHERE id = %s", (app_id,))
    report = await tracking.sweep(_deps(), uuid.UUID(uid))
    assert report.failed_runs == 1 and report.released_locks == 1
    row = owner_conn.execute("SELECT status, error FROM agent_runs WHERE user_id = %s "
                             "AND agent = 'search'", (uid,)).fetchone()
    assert row[0] == "failed" and "did not finish" in row[1]
    assert owner_conn.execute("SELECT locked_by FROM applications WHERE id = %s",
                              (app_id,)).fetchone()[0] is None
    runs = (await client.get("/api/v1/agent-runs?agent=tracking", headers=h)).json()
    assert runs and runs[0]["status"] == "succeeded"  # the sweep is itself an audited run


async def test_tracking_follow_up_reminder_is_sent_once(client: httpx.AsyncClient,
                                                        owner_conn: Any) -> None:
    auth = await ready_user(client)
    h, uid = auth["headers"], uuid.UUID(auth["user_id"])
    job = next(iter(auth["jobs"].values()))
    app_id = (await _prepare(client, h, job["id"]))["application"]["id"]
    r = await client.patch(f"/api/v1/applications/{app_id}/status", headers=h,
                           json={"status": "applied", "note": "applied by email"})
    assert r.status_code == 200, r.text
    later = datetime.now(UTC) + timedelta(days=15)
    first = await tracking.sweep(_deps(), uid, now=later, verify=False)
    second = await tracking.sweep(_deps(), uid, now=later, verify=False)
    assert first.follow_ups == 1 and second.follow_ups == 0


# --- notifications -------------------------------------------------------------------------

class FakeSender:
    enabled = True

    def __init__(self, fail: bool = False) -> None:
        self.sent: list[OutgoingEmail] = []
        self.fail = fail

    async def send(self, message: OutgoingEmail) -> None:
        if self.fail:
            raise ConnectionRefusedError("smtp down")
        self.sent.append(message)


async def test_email_delivery_is_opt_in_once_and_retried(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    h, uid = auth["headers"], uuid.UUID(auth["user_id"])
    sm = get_sessionmaker()
    async with sm() as session:
        await set_session_user(session, uid)
        notify(session, uid, "approval_needed", "Review documents: SDET at Acme",
               "Ready for approval.", "/applications/x")
        notify(session, uid, "new_matches", "3 new matching jobs")  # not an email type
        await session.commit()

    sender = FakeSender()
    async with sm() as session:
        assert await deliver_email(session, uid, sender) == 0  # email is off by default
    r = await client.put("/api/v1/preferences", headers=h,
                         json={"notification_settings": {"email_enabled": True}})
    assert r.status_code == 200, r.text
    r = await client.put("/api/v1/preferences", headers=h,
                         json={"notification_settings": {"email_enabled": "maybe"}})
    assert r.status_code == 422

    failing = FakeSender(fail=True)
    async with sm() as session:
        assert await deliver_email(session, uid, failing) == 0
    async with sm() as session:
        assert await deliver_email(session, uid, sender) == 1  # retried after the failure
    async with sm() as session:
        assert await deliver_email(session, uid, sender) == 0  # never sent twice
    msg = sender.sent[0]
    assert msg.to == "jane@example.com"
    assert msg.subject == "Job-Hunter: Review documents: SDET at Acme"
    assert f"{get_settings().app_base_url}/applications/x" in msg.text


async def test_digest_counts_activity_and_respects_setting(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h, uid = auth["headers"], uuid.UUID(auth["user_id"])
    job = next(iter(auth["jobs"].values()))
    await _prepare(client, h, job["id"])
    sm = get_sessionmaker()
    async with sm() as session:
        digest = await build_digest(session, uid, "daily")
    assert digest.new_matches >= 1 and digest.applications_prepared == 1
    assert digest.pending_approvals == 1
    async with sm() as session:
        assert await send_digest(session, uid, "weekly") is None  # user gets daily (default)
    async with sm() as session:
        note = await send_digest(session, uid, "daily")
    assert note is not None and note.type == "digest" and "1 waiting" in (note.body or "")
    await client.put("/api/v1/preferences", headers=h,
                     json={"notification_settings": {"digest": "off"}})
    async with sm() as session:
        assert await send_digest(session, uid, "daily") is None


# --- health --------------------------------------------------------------------------------

async def test_system_health_reports_agents(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/v1/system/health")).status_code == 401
    auth = await ready_user(client)
    r = await client.get("/api/v1/system/health", headers=auth["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["database"] == "ok"
    assert body["redis"] in ("ok", "unavailable")
    assert body["worker"] == "inline"  # tests run tasks inline
    agents = {a["agent"]: a for a in body["agents"]}
    assert agents["search"]["successes_24h"] >= 1 and agents["search"]["state"] == "ok"


# --- login throttling ----------------------------------------------------------------------

async def test_failed_logins_are_throttled_per_account(client: httpx.AsyncClient,
                                                       owner_conn: Any) -> None:
    await register_and_login(client)
    await register_and_login(client, email="other@example.com")
    bad = {"email": "jane@example.com", "password": "wrong password!"}
    for _ in range(3):
        assert (await client.post("/api/v1/auth/login", json=bad)).status_code == 401
    good = {"email": "jane@example.com", "password": PASSWORD}
    assert (await client.post("/api/v1/auth/login", json=good)).status_code == 200  # clears
    for _ in range(5):
        assert (await client.post("/api/v1/auth/login", json=bad)).status_code == 401
    r = await client.post("/api/v1/auth/login", json=good)
    assert r.status_code == 429  # even the right password waits out the window
    assert int(r.headers["Retry-After"]) > 0
    assert r.json()["error"]["code"] == "too_many_attempts"
    other = {"email": "other@example.com", "password": PASSWORD}
    assert (await client.post("/api/v1/auth/login", json=other)).status_code == 200
    throttled = owner_conn.execute(
        "SELECT count(*) FROM audit_events WHERE action = 'auth.login_throttled'").fetchone()[0]
    assert throttled == 1


# --- account export and deletion -----------------------------------------------------------

async def test_account_export_contains_data_but_no_secrets(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    phone = (await client.get("/api/v1/profile", headers=h)).json()["phone"]
    assert phone
    job = next(iter(auth["jobs"].values()))
    await _prepare(client, h, job["id"])
    r = await client.get("/api/v1/account/export", headers=h)
    assert r.status_code == 200, r.text
    assert "attachment" in r.headers["content-disposition"]
    data = r.json()
    assert data["account"]["email"] == "jane@example.com"
    assert "password_hash" not in data["account"]
    assert data["profile"]["phone"] == phone  # decrypted for its owner
    assert data["profile_facts"] and data["resumes"] and data["applications"]
    assert data["application_events"] and data["resume_versions"] and data["cover_letters"]
    assert all("embedding" not in f for f in data["profile_facts"])
    assert any(e["action"] == "account.exported" for e in
               (await client.get("/api/v1/account/export", headers=h)).json()["audit_events"])


async def test_account_deletion_removes_everything_for_that_user_only(
        client: httpx.AsyncClient, owner_conn: Any) -> None:
    other = await ready_user(client, email="other@example.com")
    auth = await ready_user(client)
    h, uid = auth["headers"], auth["user_id"]
    job = next(iter(auth["jobs"].values()))
    await _prepare(client, h, job["id"])
    await _prepare(client, other["headers"], job["id"])
    _as_user(owner_conn, uid)
    files = [row[0] for row in owner_conn.execute(
        "SELECT storage_key FROM resumes WHERE user_id = %s UNION ALL "
        "SELECT storage_key FROM resume_versions WHERE user_id = %s AND storage_key IS NOT NULL",
        (uid, uid)).fetchall()]
    root = Path(get_settings().storage_local_path)
    assert files and all((root / f).exists() for f in files)

    r = await client.request("DELETE", "/api/v1/account", headers=h,
                             json={"current_password": "nope", "confirm": "DELETE"})
    assert r.status_code == 401
    r = await client.request("DELETE", "/api/v1/account", headers=h,
                             json={"current_password": PASSWORD, "confirm": "yes"})
    assert r.status_code == 422
    r = await client.request("DELETE", "/api/v1/account", headers=h,
                             json={"current_password": PASSWORD, "confirm": "DELETE"})
    assert r.status_code == 204, r.text

    for table in ("users", "applications", "application_events", "audit_events",
                  "profile_facts", "resumes", "notifications", "agent_runs"):
        column = "id" if table == "users" else "user_id"
        n = owner_conn.execute(f"SELECT count(*) FROM {table} WHERE {column} = %s",
                               (uid,)).fetchone()[0]
        assert n == 0, table
    assert not any((root / f).exists() for f in files)
    assert (await client.get("/api/v1/auth/me", headers=h)).status_code == 401
    login = {"email": "jane@example.com", "password": PASSWORD}
    assert (await client.post("/api/v1/auth/login", json=login)).status_code == 401
    # The other user is untouched, and history stays append-only for everyone else.
    _as_user(owner_conn, other["user_id"])
    oh = other["headers"]
    assert len((await client.get("/api/v1/applications", headers=oh)).json()) == 1
    with pytest.raises(Exception, match="append-only"):
        owner_conn.execute("DELETE FROM application_events WHERE user_id = %s",
                           (other["user_id"],))
    deleted = owner_conn.execute(
        "SELECT count(*) FROM audit_events WHERE action = 'account.deleted' "
        "AND user_id IS NULL").fetchone()[0]
    assert deleted == 1


# --- daily top-up: recent postings, no repeats ------------------------------------------------

async def _picks(user_id: str) -> list[str]:
    async with get_sessionmaker()() as session:
        return [str(j) for j in await auto_prepare.candidates(session, uuid.UUID(user_id))]


async def test_auto_prepare_only_picks_recent_postings(client: httpx.AsyncClient,
                                                       owner_conn: Any) -> None:
    auth = await ready_user(client)
    h, uid = auth["headers"], auth["user_id"]
    await _set_automation(client, h, automation_mode="assisted", auto_prepare_applications=True,
                          max_auto_prepare_per_run=20, daily_application_limit=20)
    first = await _picks(uid)
    assert first
    # Older than the user's 7-day freshness window: skipped, even though it scores well.
    owner_conn.execute("UPDATE job_postings SET posted_at = now() - interval '30 days' "
                       "WHERE id = %s", (first[0],))
    again = await _picks(uid)
    assert first[0] not in again
    assert set(again) == set(first[1:])
    # No posting date from the source: first-seen time decides.
    owner_conn.execute("UPDATE job_postings SET posted_at = NULL WHERE id = %s", (first[0],))
    assert first[0] in await _picks(uid)


async def test_auto_prepare_strict_rules_us_dated_and_title_words(
        client: httpx.AsyncClient, owner_conn: Any) -> None:
    auth = await ready_user(client)
    h, uid = auth["headers"], auth["user_id"]
    await _set_automation(client, h, automation_mode="assisted", auto_prepare_applications=True,
                          max_auto_prepare_per_run=20, daily_application_limit=20)
    picks = await _picks(uid)
    assert len(picks) >= 4
    us, abroad, undated, hardware = picks[:4]
    owner_conn.execute("UPDATE job_postings SET location = 'Remote (US)' WHERE id = ANY(%s)",
                       ([us, undated, hardware],))
    owner_conn.execute("UPDATE job_postings SET location = 'Bangalore, IN' WHERE id = %s",
                       (abroad,))
    owner_conn.execute("UPDATE job_postings SET posted_at = NULL WHERE id = %s", (undated,))
    owner_conn.execute("UPDATE job_postings SET title = 'Hardware Test Engineer' "
                       "WHERE id = %s", (hardware,))
    # Off by default: all four are still candidates.
    assert {us, abroad, undated, hardware} <= set(await _picks(uid))
    r = await client.put("/api/v1/preferences", headers=h, json={
        "us_jobs_only": True, "require_posting_date": True,
        "excluded_title_words": ["hardware", "electrical"]})
    assert r.status_code == 200, r.text
    assert r.json()["us_jobs_only"] is True
    after = await _picks(uid)
    assert us in after
    assert abroad not in after and undated not in after and hardware not in after


async def test_auto_prepare_never_repeats_a_job_repost_or_same_role(
        client: httpx.AsyncClient, owner_conn: Any) -> None:
    auth = await ready_user(client)
    h, uid = auth["headers"], auth["user_id"]
    await _set_automation(client, h, automation_mode="assisted", auto_prepare_applications=True,
                          max_auto_prepare_per_run=20, daily_application_limit=20)
    picks = await _picks(uid)
    assert len(picks) >= 3
    done, repost, same_role = picks[0], picks[1], picks[2]
    await _prepare(client, h, done)
    row = owner_conn.execute("SELECT dedup_key, company_id, title FROM job_postings "
                             "WHERE id = %s", (done,)).fetchone()
    # The same job under a new id (a repost, or the same posting on another board).
    owner_conn.execute("UPDATE job_postings SET dedup_key = %s WHERE id = %s",
                       (row[0], repost))
    # The same title at the same company, in another location.
    owner_conn.execute("UPDATE job_postings SET company_id = %s, title = %s, "
                       "location = 'Somewhere Else' WHERE id = %s", (row[1], row[2], same_role))
    after = await _picks(uid)
    assert done not in after and repost not in after and same_role not in after
    # Picking twice without preparing returns the same jobs, never more of them.
    assert after == await _picks(uid)


async def test_auto_prepare_budget_counts_submitted_and_in_flight_only(
        client: httpx.AsyncClient, owner_conn: Any) -> None:
    auth = await ready_user(client)
    h, uid = auth["headers"], auth["user_id"]
    await _set_automation(client, h, automation_mode="assisted", auto_prepare_applications=True,
                          max_auto_prepare_per_run=5, daily_application_limit=1)
    job = (await _picks(uid))[0]
    out = await _prepare(client, h, job)
    app_id = out["application"]["id"]
    assert await _picks(uid) == []  # waiting for approval: it counts against today
    _as_user(owner_conn, uid)
    # Being prepared right now (started minutes ago): still counts.
    owner_conn.execute("UPDATE applications SET status = 'analyzed' WHERE id = %s", (app_id,))
    assert await _picks(uid) == []
    # A run that stopped early (hours ago) does not use up the day.
    owner_conn.execute("UPDATE applications SET status = 'failed', "
                       "created_at = now() - interval '2 hours' WHERE id = %s", (app_id,))
    assert len(await _picks(uid)) == 1
    # Submitted today: counts, and the day's target is reached.
    owner_conn.execute("UPDATE applications SET status = 'applied', submitted_at = now() "
                       "WHERE id = %s", (app_id,))
    assert await _picks(uid) == []
    # Submitted yesterday: today starts fresh.
    owner_conn.execute("UPDATE applications SET submitted_at = now() - interval '2 days' "
                       "WHERE id = %s", (app_id,))
    assert len(await _picks(uid)) == 1


async def test_autonomous_auto_prepare_skips_forms_it_cannot_submit(
        client: httpx.AsyncClient, owner_conn: Any) -> None:
    auth = await ready_user(client)
    h, uid = auth["headers"], auth["user_id"]
    await _set_automation(client, h, automation_mode="assisted", auto_prepare_applications=True,
                          max_auto_prepare_per_run=20, daily_application_limit=20)
    job = (await _picks(uid))[0]
    owner_conn.execute("UPDATE job_postings SET apply_url = 'https://careers.example.com/apply' "
                       "WHERE id = %s", (job,))
    assert job in await _picks(uid)  # assisted: the user can still apply by hand
    await _set_automation(client, h, automation_mode="autonomous", current_password=PASSWORD)
    assert job not in await _picks(uid)  # autonomous: no adapter, so it could never submit


async def _picks_at(user_id: str, now: datetime) -> list[str]:
    async with get_sessionmaker()() as session:
        return [str(j) for j in await auto_prepare.candidates(session, uuid.UUID(user_id),
                                                              now=now)]


async def test_auto_prepare_never_stalls_on_applications_left_waiting(
        client: httpx.AsyncClient, owner_conn: Any) -> None:
    """An application stuck waiting (a CAPTCHA, unanswered questions, an approval the user
    never gave) used to hold a slot forever: ten of them and the autopilot stopped for good."""
    auth = await ready_user(client)
    h, uid = auth["headers"], auth["user_id"]
    await _set_automation(client, h, automation_mode="assisted", auto_prepare_applications=True,
                          max_auto_prepare_per_run=5, daily_application_limit=1)
    job = (await _picks(uid))[0]
    app_id = (await _prepare(client, h, job))["application"]["id"]
    assert await _picks(uid) == []  # waiting for approval since today: holds today's slot
    tomorrow = datetime.now(UTC) + timedelta(days=1)
    assert len(await _picks_at(uid, tomorrow)) == 1  # but not tomorrow's

    # Ready to submit, but stopped for the user (CAPTCHA): it is the user's turn, so the
    # slot is free again today.
    _as_user(owner_conn, uid)
    owner_conn.execute("UPDATE applications SET status = 'ready_to_submit' WHERE id = %s",
                       (app_id,))
    owner_conn.execute(
        "INSERT INTO application_events (id, user_id, application_id, from_status, to_status, "
        "actor, evidence) VALUES (gen_random_uuid(), %s, %s, 'pending_approval', "
        "'ready_to_submit', 'test', '{}')", (uid, app_id))
    assert await _picks(uid) == []  # ready today with nothing pending: it will be submitted
    owner_conn.execute(
        "INSERT INTO approval_requests (id, user_id, application_id, kind, payload_snapshot, "
        "snapshot_hash, status, expires_at) VALUES (gen_random_uuid(), %s, %s, "
        "'manual_action', '{}', 'x', 'pending', now() + interval '1 day')", (uid, app_id))
    assert len(await _picks(uid)) == 1


async def test_autonomous_auto_prepare_skips_hosts_it_may_not_submit_to(
        client: httpx.AsyncClient, owner_conn: Any) -> None:
    auth = await ready_user(client)
    h, uid = auth["headers"], auth["user_id"]
    await _set_automation(client, h, automation_mode="autonomous", current_password=PASSWORD,
                          auto_prepare_applications=True, max_auto_prepare_per_run=20,
                          daily_application_limit=20)
    job = (await _picks(uid))[0]
    # A real Lever form: the adapter could submit it, but live submission is off here.
    owner_conn.execute("UPDATE job_postings SET apply_url = "
                       "'https://jobs.lever.co/acme/1234/apply' WHERE id = %s", (job,))
    assert job not in await _picks(uid)
    get_settings().live_submission_enabled = True
    try:
        assert job in await _picks(uid)
    finally:
        get_settings().live_submission_enabled = False


async def test_needs_you_list_and_count_agree(client: httpx.AsyncClient, owner_conn: Any) -> None:
    """An application stopped for a CAPTCHA is ready_to_submit with a pending manual step:
    it shows under "Needs you", and the Overview count includes it."""
    auth = await ready_user(client)
    h, uid = auth["headers"], auth["user_id"]
    await _set_automation(client, h, automation_mode="assisted")
    job = (await client.get("/api/v1/jobs", headers=h)).json()[0]["id"]
    app_id = (await _prepare(client, h, job))["application"]["id"]
    _as_user(owner_conn, uid)
    owner_conn.execute("UPDATE approval_requests SET status = 'superseded' "
                       "WHERE application_id = %s", (app_id,))
    owner_conn.execute("UPDATE applications SET status = 'ready_to_submit' WHERE id = %s",
                       (app_id,))
    listed = (await client.get("/api/v1/applications?needs_you=true", headers=h)).json()
    assert listed == []
    owner_conn.execute(
        "INSERT INTO approval_requests (id, user_id, application_id, kind, payload_snapshot, "
        "snapshot_hash, status, expires_at) VALUES (gen_random_uuid(), %s, %s, "
        "'manual_action', '{\"blocker\": \"captcha\"}', 'x', 'pending', "
        "now() + interval '1 day')", (uid, app_id))
    listed = (await client.get("/api/v1/applications?needs_you=true", headers=h)).json()
    assert [a["id"] for a in listed] == [app_id] and listed[0]["needs_you"] is True
    summary = (await client.get("/api/v1/reports/summary?days=7", headers=h)).json()
    assert summary["pending_approvals"] == 1


async def test_automation_state_reports_live_submission_and_todays_use(
        client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    state = (await client.get("/api/v1/automation", headers=h)).json()
    assert state["live_submission_enabled"] is False and state["used_today"] == 0
    get_settings().live_submission_enabled = True
    try:
        state = (await client.get("/api/v1/automation", headers=h)).json()
        assert state["live_submission_enabled"] is True
    finally:
        get_settings().live_submission_enabled = False
