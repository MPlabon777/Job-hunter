"""Phone push alerts (ntfy): settings API, delivery, test alert, and the named digest."""

import uuid
from datetime import UTC, datetime

import httpx
import psycopg
import pytest
from sqlalchemy import update

from app.db.models import Application
from app.db.session import get_sessionmaker, set_session_user
from app.services import push
from app.services.notifications import build_digest, deliver_push, notify, send_digest
from app.services.push import NtfySender, PushMessage, PushUrlError, validate_push_url
from tests.conftest import OWNER_DSN, register_and_login
from tests.integration.agent_helpers import ready_user

TOPIC = "https://ntfy.sh/jobhunter-test-k39xq2"


class FakePush:
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[tuple[str, str | None, PushMessage]] = []
        self.fail = fail

    async def send(self, url: str, token: str | None, message: PushMessage) -> None:
        if self.fail:
            raise ConnectionRefusedError("ntfy down")
        self.sent.append((url, token, message))


@pytest.fixture
def fake_push() -> object:
    original = push.get_push_sender()
    sender = FakePush()
    push.set_push_sender(sender)
    yield sender
    push.set_push_sender(original)


@pytest.mark.parametrize("url", [
    "http://ntfy.sh/topic",                # not https
    "https://ntfy.sh/",                    # no topic
    "https://localhost/topic",             # loopback
    "https://127.0.0.1/topic",
    "https://10.0.0.5/topic",              # private network
    "https://169.254.169.254/latest",      # cloud metadata address
    "https://user:pw@ntfy.sh/topic",       # credentials in the URL
    "https://ntfy.sh/topic?x=1",
    "https://router.local/topic",
])
def test_push_url_rejects_unsafe_or_incomplete(url: str) -> None:
    with pytest.raises(PushUrlError):
        validate_push_url(url)


def test_push_url_accepts_ntfy_topics() -> None:
    assert validate_push_url(f"  {TOPIC} ") == TOPIC
    assert validate_push_url("https://ntfy.example.org/jobs") == "https://ntfy.example.org/jobs"


async def test_push_settings_are_private_encrypted_and_isolated(
        client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    h = auth["headers"]
    assert (await client.get("/api/v1/notifications/push", headers=h)).json() == \
        {"configured": False, "host": None, "protected": False}
    r = await client.put("/api/v1/notifications/push", headers=h,
                         json={"url": "https://127.0.0.1/x"})
    assert r.status_code == 422
    r = await client.put("/api/v1/notifications/push", headers=h,
                         json={"url": TOPIC, "token": "tk_secret"})
    assert r.status_code == 200, r.text
    body = r.json()
    # The topic URL is a secret: only the host comes back.
    assert body == {"configured": True, "host": "ntfy.sh", "protected": True}
    assert "jobhunter-test" not in r.text

    with psycopg.connect(OWNER_DSN) as conn:
        conn.execute("SELECT set_config('app.user_id', %s, false)", (auth["user_id"],))
        raw = conn.execute("SELECT push_url, push_token FROM user_preferences "
                           "WHERE user_id = %s", (auth["user_id"],)).fetchone()
        actions = [a for (a,) in conn.execute(
            "SELECT action FROM audit_events WHERE user_id = %s", (auth["user_id"],))]
    assert raw is not None and "ntfy.sh" not in raw[0] and "tk_secret" not in raw[1]
    assert "notifications.push_set" in actions

    other = await register_and_login(client, email="bob@example.com")
    assert (await client.get("/api/v1/notifications/push",
                             headers=other["headers"])).json()["configured"] is False

    export = (await client.get("/api/v1/account/export", headers=h))
    if export.status_code == 200:
        assert "tk_secret" not in export.text

    r = await client.delete("/api/v1/notifications/push", headers=h)
    assert r.json()["configured"] is False


async def test_test_alert(client: httpx.AsyncClient, fake_push: FakePush) -> None:
    auth = await register_and_login(client)
    h = auth["headers"]
    r = await client.post("/api/v1/notifications/push/test", headers=h)
    assert r.status_code == 422  # nothing saved yet
    await client.put("/api/v1/notifications/push", headers=h, json={"url": TOPIC})
    r = await client.post("/api/v1/notifications/push/test", headers=h)
    assert r.status_code == 200 and r.json() == {"sent": True}
    url, token, message = fake_push.sent[0]
    assert url == TOPIC and token is None and message.title == "Job-Hunter test alert"
    fake_push.fail = True
    r = await client.post("/api/v1/notifications/push/test", headers=h)
    assert r.status_code == 422 and r.json()["error"]["code"] == "push_failed"


async def test_push_delivery_once_retried_and_by_type(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    h, uid = auth["headers"], uuid.UUID(auth["user_id"])
    sm = get_sessionmaker()
    async with sm() as session:
        await set_session_user(session, uid)
        notify(session, uid, "applied", "Applied: SDET at Acme", "Confirmation ABC-1.",
               "/applications/a1")
        notify(session, uid, "manual_action_needed", "Action needed: QA Lead at Beta",
               "A CAPTCHA needs you.", "/applications/a2")
        notify(session, uid, "new_matches", "3 new matching jobs")  # not a push type
        await session.commit()

    sender = FakePush()
    async with sm() as session:
        assert await deliver_push(session, uid, sender) == 0  # no topic saved: nothing goes
    await client.put("/api/v1/notifications/push", headers=h, json={"url": TOPIC})

    async with sm() as session:
        assert await deliver_push(session, uid, FakePush(fail=True)) == 0
    async with sm() as session:
        assert await deliver_push(session, uid, sender) == 2  # retried after the failure
    async with sm() as session:
        assert await deliver_push(session, uid, sender) == 0  # never pushed twice
    applied, action = (m for _, _, m in sender.sent)
    assert applied.title == "Applied: SDET at Acme" and not applied.urgent
    assert applied.tag == "white_check_mark"
    assert applied.click_url is not None and applied.click_url.endswith("/applications/a1")
    assert action.urgent  # a CAPTCHA or question rings the phone

    # The user can narrow what reaches the phone.
    r = await client.put("/api/v1/preferences", headers=h,
                         json={"notification_settings": {"push_types": ["digest"]}})
    assert r.status_code == 200, r.text
    async with sm() as session:
        await set_session_user(session, uid)
        notify(session, uid, "applied", "Applied: Other at Gamma")
        await session.commit()
    async with sm() as session:
        assert await deliver_push(session, uid, sender) == 0


async def test_digest_names_applied_and_waiting_jobs(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h, uid = auth["headers"], uuid.UUID(auth["user_id"])
    jobs = list(auth["jobs"].values())
    waiting = (await client.post(f"/api/v1/jobs/{jobs[0]['id']}/applications", headers=h,
                                 json={"use_llm": False})).json()["application"]
    done = (await client.post(f"/api/v1/jobs/{jobs[1]['id']}/applications", headers=h,
                              json={"use_llm": False})).json()["application"]
    sm = get_sessionmaker()
    async with sm() as session:
        await set_session_user(session, uid)
        await session.execute(update(Application).where(Application.id == done["id"])
                              .values(submitted_at=datetime.now(UTC)))
        await session.commit()
    async with sm() as session:
        digest = await build_digest(session, uid, "daily")
    assert any(jobs[1]["title"] in j for j in digest.submitted_jobs)
    assert any(jobs[0]["title"] in j for j in digest.waiting_jobs)
    assert waiting["id"]
    async with sm() as session:
        note = await send_digest(session, uid, "daily")
    assert note is not None and note.body is not None
    assert "Applied to:" in note.body and "Waiting on you:" in note.body
    assert note.link == "/applications"


async def test_ntfy_sender_request() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200 if "ok" in request.url.path else 403)

    sender = NtfySender(transport=httpx.MockTransport(handler))
    await sender.send("https://ntfy.sh/ok-topic", "tk", PushMessage(
        title="Applied: Ingénieur QA at Société", text="Confirmation 1.",
        click_url="http://localhost:3000/applications/1", urgent=True, tag="x"))
    req = seen[0]
    assert req.method == "POST" and req.content == b"Confirmation 1."
    assert req.headers["Authorization"] == "Bearer tk"
    assert req.headers["Priority"] == "high" and req.headers["Tags"] == "x"
    assert req.headers["Click"].endswith("/applications/1")
    assert req.headers["Title"].startswith("=?UTF-8?B?")  # accents survive, RFC 2047
    await sender.send("https://ntfy.sh/ok-topic", None, PushMessage(title="Applied: QA",
                                                                   text="t"))
    assert seen[1].headers["Title"] == "Applied: QA"
    assert "Authorization" not in seen[1].headers
    with pytest.raises(RuntimeError):
        await sender.send("https://ntfy.sh/denied", None, PushMessage(title="t", text="t"))
