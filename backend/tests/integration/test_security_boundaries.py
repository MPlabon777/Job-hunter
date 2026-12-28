"""Phase 8 hardening: every endpoint needs authentication, no user can reach another user's
data through any route, concurrent requests cannot duplicate or double-decide, and the
Redis-backed paths work against a live Redis when one is available."""

import asyncio
import re
import uuid
from typing import Any

import httpx
import pytest

from tests.conftest import act_as, register_and_login
from tests.integration.agent_helpers import ready_user

PUBLIC = {("POST", "/api/v1/auth/register"), ("POST", "/api/v1/auth/login"),
          ("POST", "/api/v1/auth/refresh"), ("POST", "/api/v1/auth/logout"),
          # The browser extension's sign-in, refresh and sign-out (token in the body).
          ("POST", "/api/v1/extension/auth/login"), ("POST", "/api/v1/extension/auth/refresh"),
          ("POST", "/api/v1/extension/auth/logout")}
PARAM = re.compile(r"\{(\w+)\}")
BODIES: dict[str, Any] = {
    "decision": {"approved": True}, "edits": {"content": "x" * 60},
    "status": {"status": "withdrawn"}, "state": {"state": "dismissed"},
    "{fact_id}": {"status": "rejected"}, "send": {"preview_hash": "0" * 64},
}


def _routes() -> list[tuple[str, str]]:
    from app.main import app

    out = []
    for path, ops in app.openapi()["paths"].items():
        if not path.startswith("/api/v1"):
            continue
        for method in ops:
            out.append((method.upper(), path))
    return out


def _body(path: str) -> Any:
    return BODIES.get(path.rstrip("/").rsplit("/", 1)[-1], {})


async def test_every_endpoint_requires_authentication(client: httpx.AsyncClient) -> None:
    routes = _routes()
    assert len(routes) > 50
    checked = 0
    for method, path in routes:
        if (method, path) in PUBLIC:
            continue
        url = PARAM.sub(lambda m: "x" if m.group(1) == "question_key" else str(uuid.uuid4()),
                        path)
        r = await client.request(method, url, json=_body(path))
        assert r.status_code == 401, f"{method} {path} -> {r.status_code}"
        checked += 1
    # A forged or expired token is refused the same way.
    bad = {"Authorization": "Bearer not-a-token"}
    assert (await client.get("/api/v1/applications", headers=bad)).status_code == 401
    assert checked == len(routes) - len(PUBLIC)


async def _owner_ids(client: httpx.AsyncClient, auth: dict[str, Any],
                     owner_conn: Any) -> dict[str, str]:
    h = auth["headers"]
    job = next(iter(auth["jobs"].values()))
    r = await client.post(f"/api/v1/jobs/{job['id']}/applications", headers=h,
                          json={"use_llm": False})
    app = r.json()["application"]
    runs = (await client.get("/api/v1/agent-runs", headers=h)).json()
    searches = (await client.get("/api/v1/searches", headers=h)).json()
    notes = (await client.get("/api/v1/notifications", headers=h)).json()
    facts = (await client.get("/api/v1/profile/facts", headers=h)).json()
    assert runs and searches and notes and facts
    interview_id = str(uuid.uuid4())
    act_as(owner_conn, auth["user_id"])
    owner_conn.execute(
        "INSERT INTO interviews (id, user_id, application_id, starts_at, duration_minutes, kind) "
        "VALUES (%s, %s, %s, now(), 45, 'video')", (interview_id, auth["user_id"], app["id"]))
    return {"interview_id": interview_id, "app_id": app["id"], "resume_id": auth["resume_id"],
            "version_id": app["resume_version_id"], "letter_id": app["cover_letter_id"],
            "run_id": runs[0]["id"], "search_run_id": searches[0]["id"],
            "note_id": notes[0]["id"], "fact_id": facts[0]["id"]}


async def test_no_route_reaches_another_users_data(client: httpx.AsyncClient,
                                                   owner_conn: Any) -> None:
    owner = await ready_user(client)
    ids = await _owner_ids(client, owner, owner_conn)
    other = await register_and_login(client, email="intruder@example.com")
    oh = other["headers"]

    tried = 0
    for method, path in _routes():
        names = PARAM.findall(path)
        # Jobs and companies are shared reference data; everything else is per user.
        if not names or set(names) & {"job_id", "company_id", "question_key"}:
            continue
        mapping = {n: ids["search_run_id"] if (n == "run_id" and path.startswith(
            "/api/v1/searches")) else ids[n] for n in names}
        url = PARAM.sub(lambda m, mp=mapping: mp[m.group(1)], path)  # type: ignore[misc]
        r = await client.request(method, url, headers=oh, json=_body(path))
        assert r.status_code in (403, 404), f"{method} {path} -> {r.status_code} {r.text}"
        tried += 1
    assert tried >= 20

    # Lists show nothing of the owner's.
    for path in ("/applications", "/resumes", "/resume-versions", "/cover-letters",
                 "/notifications", "/agent-runs", "/profile/facts", "/searches", "/interviews"):
        r = await client.get(f"/api/v1{path}", headers=oh)
        assert r.status_code == 200 and r.json() == [], path

    # And nothing of the owner's changed.
    h = owner["headers"]
    app = (await client.get(f"/api/v1/applications/{ids['app_id']}", headers=h)).json()
    assert app["status"] == "pending_approval"
    letter = (await client.get(f"/api/v1/cover-letters/{ids['letter_id']}", headers=h)).json()
    assert letter["status"] == "draft"
    assert (await client.get(f"/api/v1/resumes/{ids['resume_id']}", headers=h)).status_code == 200
    notes = (await client.get("/api/v1/notifications", headers=h)).json()
    assert all(n["read_at"] is None for n in notes)


async def test_concurrent_prepare_creates_one_application(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    job = next(iter(auth["jobs"].values()))
    results = await asyncio.gather(*[
        client.post(f"/api/v1/jobs/{job['id']}/applications", headers=h,
                    json={"use_llm": False}) for _ in range(4)])
    assert all(r.status_code in (200, 202) for r in results), [r.text for r in results]
    ids = {r.json()["application"]["id"] for r in results if "application" in r.json()}
    assert len(ids) == 1
    statuses = [r.json()["status"] for r in results]
    assert "awaiting_document_approval" in statuses
    assert set(statuses) <= {"awaiting_document_approval", "busy"}
    apps = (await client.get("/api/v1/applications", headers=h)).json()
    assert len(apps) == 1 and apps[0]["status"] == "pending_approval"


async def test_concurrent_document_decisions_apply_once(client: httpx.AsyncClient,
                                                        owner_conn: Any) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    job = next(iter(auth["jobs"].values()))
    r = await client.post(f"/api/v1/jobs/{job['id']}/applications", headers=h,
                          json={"use_llm": False})
    app_id = r.json()["application"]["id"]
    results = await asyncio.gather(*[
        client.post(f"/api/v1/applications/{app_id}/documents/decision", headers=h,
                    json={"approved": i % 2 == 0}) for i in range(4)])
    codes = sorted(r.status_code for r in results)
    assert codes[0] == 200 and set(codes) <= {200, 409}, [r.text for r in results]
    owner_conn.execute("SELECT set_config('app.user_id', %s, false)", (auth["user_id"],))
    decided = owner_conn.execute(
        "SELECT count(*) FROM application_events WHERE application_id = %s "
        "AND from_status = 'pending_approval'", (app_id,)).fetchone()[0]
    assert decided == 1  # exactly one decision took effect; the rest were refused or busy
    decisions = owner_conn.execute(
        "SELECT status FROM approval_requests WHERE application_id = %s AND kind = 'documents'",
        (app_id,)).fetchall()
    assert len(decisions) == 1 and decisions[0][0] in ("approved", "rejected")


# --- live Redis (skipped when no Redis server is reachable) --------------------------------

def _redis_available() -> bool:
    import socket

    from app.core.config import get_settings

    url = get_settings().redis_url
    host_port = url.split("//", 1)[1].split("/", 1)[0]
    host, _, port = host_port.rpartition(":")
    try:
        with socket.create_connection((host or "localhost", int(port or 6379)), timeout=0.5):
            return True
    except OSError:
        return False


needs_redis = pytest.mark.skipif(not _redis_available(), reason="no Redis server")


@needs_redis
async def test_login_limiter_shares_counts_through_redis() -> None:
    from app.core.config import get_settings
    from app.core.ratelimit import LoginLimiter, MemoryStore, RedisStore, TooManyAttempts

    email = f"{uuid.uuid4()}@example.com"
    url = get_settings().redis_url
    # Two API replicas, each with its own process memory, share the Redis counters.
    a = LoginLimiter(RedisStore(url), MemoryStore(), max_failures=3, window_seconds=30)
    b = LoginLimiter(RedisStore(url), MemoryStore(), max_failures=3, window_seconds=30)
    await a.failed(email, None)
    await b.failed(email, None)
    await a.failed(email, None)
    with pytest.raises(TooManyAttempts) as exc:
        await b.check(email, None)
    assert 0 < exc.value.retry_after <= 30
    await b.succeeded(email, None)
    await a.check(email, None)


@needs_redis
async def test_worker_heartbeat_round_trip(client: httpx.AsyncClient,
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import get_settings
    from app.services import health

    await health.write_heartbeat()
    state, age = await health._redis_status()
    assert state == "ok" and age is not None and age < 5
    monkeypatch.setattr(get_settings(), "celery_eager", False)
    auth = await register_and_login(client)
    body = (await client.get("/api/v1/system/health", headers=auth["headers"])).json()
    assert body["redis"] == "ok" and body["worker"] == "ok"
