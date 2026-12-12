"""The Central Orchestrator: workflow, approval interrupt, pause, locking, isolation."""

import uuid

import httpx

from app.db.session import get_sessionmaker, set_session_user
from app.services import applications as apps
from tests.integration.agent_helpers import ready_user

EXPECTED_STEPS = ["guard", "filter", "research", "resume", "cover_letter"]


async def _prepare(client: httpx.AsyncClient, h: dict[str, str], job_id: str,
                   **body: object) -> httpx.Response:
    return await client.post(f"/api/v1/jobs/{job_id}/applications", headers=h,
                             json={"use_llm": False, **body})


async def test_pipeline_pauses_for_document_approval(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    job = auth["jobs"]["Senior SDET"]
    r = await _prepare(client, h, job["id"])
    assert r.status_code == 202, r.text
    out = r.json()
    assert out["status"] == "awaiting_document_approval", out
    assert out["steps"] == EXPECTED_STEPS
    app = out["application"]
    assert app["status"] == "pending_approval"
    assert app["resume_version_id"] and app["cover_letter_id"]
    assert app["submitted_at"] is None

    detail = (await client.get(f"/api/v1/applications/{app['id']}", headers=h)).json()
    assert [e["to_status"] for e in detail["events"]] == [
        "discovered", "analyzed", "materials_prepared", "pending_approval"]
    assert detail["approvals"][0]["status"] == "pending"

    # Research-only mode (the default): approval keeps everything, submits nothing.
    r = await client.post(f"/api/v1/applications/{app['id']}/documents/decision", headers=h,
                          json={"approved": True})
    assert r.status_code == 200, r.text
    done = r.json()
    assert done["status"] == "completed" and done["application"]["status"] == \
        "materials_prepared"
    rv = (await client.get(f"/api/v1/resume-versions/{app['resume_version_id']}",
                           headers=h)).json()
    assert rv["status"] == "approved"
    r = await client.post(f"/api/v1/applications/{app['id']}/documents/decision", headers=h,
                          json={"approved": True})
    assert r.status_code == 409  # nothing pending any more

    audit_actions = [a for a in (await client.get(f"/api/v1/applications/{app['id']}",
                                                  headers=h)).json()["approvals"]]
    assert audit_actions[0]["status"] == "approved"


async def test_assisted_mode_reaches_ready_to_submit_only(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    r = await client.put("/api/v1/automation", headers=h, json={"automation_mode": "assisted"})
    assert r.status_code == 200, r.text
    job = auth["jobs"]["Senior SDET"]
    app = (await _prepare(client, h, job["id"])).json()["application"]
    out = (await client.post(f"/api/v1/applications/{app['id']}/documents/decision", headers=h,
                             json={"approved": True})).json()
    assert out["application"]["status"] == "ready_to_submit"
    assert out["application"]["submitted_at"] is None  # Phase 4 cannot submit


async def test_rejecting_documents_then_regenerating(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    job = auth["jobs"]["Senior SDET"]
    first = (await _prepare(client, h, job["id"])).json()["application"]
    out = (await client.post(f"/api/v1/applications/{first['id']}/documents/decision",
                             headers=h, json={"approved": False, "reason": "too long"})).json()
    assert out["application"]["status"] == "materials_prepared"
    rv = (await client.get(f"/api/v1/resume-versions/{first['resume_version_id']}",
                           headers=h)).json()
    assert rv["status"] == "rejected"
    again = (await _prepare(client, h, job["id"])).json()
    assert again["application"]["id"] == first["id"]  # same application, new materials
    assert again["application"]["resume_version_id"] != first["resume_version_id"]
    assert again["status"] == "awaiting_document_approval"


async def test_regenerating_supersedes_pending_approval(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    job = auth["jobs"]["Senior SDET"]
    first = (await _prepare(client, h, job["id"])).json()["application"]
    await _prepare(client, h, job["id"])
    approvals = (await client.get(f"/api/v1/applications/{first['id']}",
                                  headers=h)).json()["approvals"]
    assert sorted(a["status"] for a in approvals) == ["pending", "superseded"]


async def test_pipeline_respects_pause_and_rules(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    job = auth["jobs"]["Senior SDET"]
    await client.post("/api/v1/automation/pause", headers=h)
    out = (await _prepare(client, h, job["id"])).json()
    assert out["status"] == "halted" and out["halt_reason"] == "Automation is paused"
    assert out["steps"] == ["guard"]
    await client.post("/api/v1/automation/resume", headers=h)

    await client.put("/api/v1/preferences", headers=h, json={"min_match_score": 100})
    out = (await _prepare(client, h, job["id"])).json()
    assert out["status"] == "halted" and "below your minimum" in out["halt_reason"]
    assert out["steps"] == ["guard", "filter"]
    forced = (await _prepare(client, h, job["id"], force=True)).json()
    assert forced["status"] == "awaiting_document_approval"


async def test_locked_application_is_not_touched(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    job = auth["jobs"]["Senior SDET"]
    user_id = uuid.UUID(auth["user_id"])
    async with get_sessionmaker()() as session:
        await set_session_user(session, user_id)
        app = await apps.get_or_create(session, user_id, uuid.UUID(job["id"]), "test")
        assert await apps.acquire_lock(session, app.id, "another-worker")
        assert not await apps.acquire_lock(session, app.id, "third-worker")
        await session.commit()
    out = (await _prepare(client, h, job["id"])).json()
    assert out["status"] == "busy"
    assert out["application"]["status"] == "discovered"
    async with get_sessionmaker()() as session:
        await set_session_user(session, user_id)
        await apps.release_lock(session, app.id, "another-worker")
        await session.commit()
    assert (await _prepare(client, h, job["id"])).json()["status"] == \
        "awaiting_document_approval"


async def test_users_cannot_reach_each_others_applications(client: httpx.AsyncClient) -> None:
    a = await ready_user(client)
    app = (await _prepare(client, a["headers"], a["jobs"]["Senior SDET"]["id"])).json()
    b = await ready_user(client, email="bob@example.com", search=False)
    hb = b["headers"]
    app_id = app["application"]["id"]
    assert (await client.get(f"/api/v1/applications/{app_id}", headers=hb)).status_code == 404
    r = await client.post(f"/api/v1/applications/{app_id}/documents/decision", headers=hb,
                          json={"approved": True})
    assert r.status_code == 404
    rv = app["application"]["resume_version_id"]
    assert (await client.get(f"/api/v1/resume-versions/{rv}", headers=hb)).status_code == 404
    assert (await client.get("/api/v1/applications", headers=hb)).json() == []
    assert (await client.get("/api/v1/agent-runs", headers=hb)).json() == []


async def test_manual_status_tracking(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    app = (await _prepare(client, h, auth["jobs"]["Senior SDET"]["id"])).json()["application"]
    url = f"/api/v1/applications/{app['id']}/status"
    r = await client.patch(url, headers=h, json={"status": "interview"})
    assert r.status_code == 409  # can't interview before applying
    r = await client.patch(url, headers=h, json={"status": "submitting"})
    assert r.status_code == 409  # system-only status
    r = await client.patch(url, headers=h, json={"status": "applied", "note": "applied by hand"})
    assert r.status_code == 200 and r.json()["submitted_at"]
    r = await client.patch(url, headers=h, json={"status": "interview"})
    assert r.json()["status"] == "interview"
    events = (await client.get(f"/api/v1/applications/{app['id']}", headers=h)).json()["events"]
    manual = next(e for e in events if e["to_status"] == "applied")
    assert manual["actor"] == "user" and manual["evidence"]["manual"] is True
