"""User-level data isolation, enforced twice: in queries and by PostgreSQL RLS."""

import httpx
import psycopg
import pytest

from tests.conftest import register_and_login
from tests.fixtures.resumes import build_docx_resume

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


async def test_user_cannot_see_or_change_another_users_data(client: httpx.AsyncClient) -> None:
    alice = await register_and_login(client, "alice@example.com")
    bob = await register_and_login(client, "bob@example.com")
    r = await client.post("/api/v1/resumes", headers=alice["headers"],
                          files={"file": ("a.docx", build_docx_resume(), DOCX)})
    resume_id = r.json()["id"]
    await client.post(f"/api/v1/resumes/{resume_id}/parse", headers=alice["headers"])
    fact_id = (await client.get("/api/v1/profile/facts", headers=alice["headers"])).json()[0]["id"]

    b = bob["headers"]
    assert (await client.get(f"/api/v1/resumes/{resume_id}", headers=b)).status_code == 404
    assert (await client.get(f"/api/v1/resumes/{resume_id}/download", headers=b)).status_code == 404
    assert (await client.post(f"/api/v1/resumes/{resume_id}/parse", headers=b)).status_code == 404
    assert (await client.delete(f"/api/v1/resumes/{resume_id}", headers=b)).status_code == 404
    r = await client.patch(f"/api/v1/profile/facts/{fact_id}", headers=b,
                           json={"status": "verified"})
    assert r.status_code == 404
    assert (await client.get("/api/v1/resumes", headers=b)).json() == []
    assert (await client.get("/api/v1/profile/facts", headers=b)).json() == []
    assert (await client.get("/api/v1/profile", headers=b)).json()["first_name"] is None


async def test_rls_blocks_the_app_role_without_user_context(
    client: httpx.AsyncClient, app_conn
) -> None:  # type: ignore[no-untyped-def]
    alice = await register_and_login(client, "alice@example.com")
    bob = await register_and_login(client, "bob@example.com")
    await client.patch("/api/v1/profile", headers=alice["headers"], json={"first_name": "Alice"})

    assert app_conn.execute("SELECT count(*) FROM user_profiles").fetchone()[0] == 0
    app_conn.execute("SELECT set_config('app.user_id', %s, false)", (bob["user_id"],))
    rows = app_conn.execute("SELECT user_id::text FROM user_profiles").fetchall()
    assert rows == [(bob["user_id"],)]
    # Writing a row for another user is refused by the WITH CHECK clause.
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app_conn.execute(
            "INSERT INTO notifications (id, user_id, type, title, channel) "
            "VALUES (gen_random_uuid(), %s, 't', 't', 'in_app')", (alice["user_id"],))
    # Updating another user's rows silently matches nothing.
    app_conn.execute("UPDATE user_profiles SET first_name = 'Mallory' WHERE user_id = %s",
                     (alice["user_id"],))
    app_conn.execute("SELECT set_config('app.user_id', %s, false)", (alice["user_id"],))
    assert app_conn.execute("SELECT first_name FROM user_profiles").fetchone()[0] == "Alice"


async def test_audit_trail_is_written_and_append_only(
    client: httpx.AsyncClient, app_conn
) -> None:  # type: ignore[no-untyped-def]
    auth = await register_and_login(client)
    await client.put("/api/v1/automation", headers=auth["headers"],
                     json={"automation_mode": "assisted"})
    await client.post("/api/v1/automation/pause", headers=auth["headers"])
    actions = [r[0] for r in app_conn.execute(
        "SELECT action FROM audit_events WHERE user_id = %s ORDER BY created_at",
        (auth["user_id"],)).fetchall()]
    assert actions == ["auth.register", "auth.login", "automation.update", "automation.pause"]
    detail = app_conn.execute(
        "SELECT details FROM audit_events WHERE action = 'automation.update'").fetchone()[0]
    assert detail["before"]["automation_mode"] == "research_only"
    assert detail["after"]["automation_mode"] == "assisted"
    with pytest.raises(psycopg.errors.RaiseException):
        app_conn.execute("DELETE FROM audit_events")
    with pytest.raises(psycopg.errors.RaiseException):
        app_conn.execute("UPDATE audit_events SET action = 'x'")


async def test_audit_never_stores_secrets(client: httpx.AsyncClient, app_conn) -> None:  # type: ignore[no-untyped-def]
    auth = await register_and_login(client)
    await client.put("/api/v1/profile/answers", headers=auth["headers"], json={
        "question_key": "salary_expectation", "question_text": "Expected salary?",
        "answer": "SECRET-ANSWER-123", "sensitive": True})
    await client.patch("/api/v1/profile", headers=auth["headers"], json={"phone": "+1 555 0199"})
    dump = str(app_conn.execute("SELECT details FROM audit_events").fetchall())
    assert "SECRET-ANSWER-123" not in dump and "0199" not in dump
    assert "correct horse" not in dump


async def test_health(client: httpx.AsyncClient) -> None:
    r = await client.get("/health")
    assert r.json() == {"status": "ok", "database": "ok"}
