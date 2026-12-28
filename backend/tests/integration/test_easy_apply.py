"""Easy apply end to end against the mock ATS in a real browser: one tap, one review, Send."""

import uuid
from datetime import timedelta
from typing import Any

import httpx

from app.db.session import get_sessionmaker
from app.services.discovery import run_discovery
from app.sources.mock import MockAdapter
from mock_sites import ats as mock_ats
from tests.integration.agent_helpers import ready_user
from tests.integration.test_application_agent import (  # noqa: F401  (fixtures)
    _job,
    _user_with_job,
    ats_url,
    reset_ats,
)

URL = "/api/v1/easy-apply"


async def _overview(client: httpx.AsyncClient, h: dict[str, str]) -> dict[str, Any]:
    r = await client.get(URL, headers=h)
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


async def _apply(client: httpx.AsyncClient, h: dict[str, str], *job_ids: str) -> dict[str, Any]:
    r = await client.post(URL, headers=h, json={"job_ids": list(job_ids)})
    assert r.status_code == 202, r.text
    return r.json()  # type: ignore[no-any-return]


async def _hash(client: httpx.AsyncClient, h: dict[str, str], app_id: str) -> str:
    detail = (await client.get(f"/api/v1/applications/{app_id}", headers=h)).json()
    return next(str(a["snapshot_hash"]) for a in detail["approvals"]
                if a["kind"] == "submission" and a["status"] == "pending")


async def _add_jobs(user_id: str, base: str, *jobs: dict[str, Any]) -> None:
    async with get_sessionmaker()() as session:
        await run_discovery(session, uuid.UUID(user_id),
                            {"mock": MockAdapter(base, jobs=list(jobs))})
        await session.commit()


async def _score(client: httpx.AsyncClient, h: dict[str, str]) -> None:
    for j in (await client.get("/api/v1/jobs", headers=h)).json():
        r = await client.post(f"/api/v1/jobs/{j['id']}/match", headers=h, json={"use_llm": False})
        assert r.status_code == 200, r.text


async def test_one_tap_one_review_then_send(client: httpx.AsyncClient, ats_url: str) -> None:  # noqa: F811
    auth = await _user_with_job(client, ats_url, "ez-1")
    h, job_id = auth["headers"], auth["job"]["id"]
    await _score(client, h)
    before = await _overview(client, h)
    match = before["matches"][0]
    assert match["job_id"] == job_id and match["one_tap"] and "Playwright" in match["matched"]
    assert before["items"] == []

    assert (await _apply(client, h, job_id))["started"] == [job_id]
    after = await _overview(client, h)
    assert after["matches"] == []
    item = after["items"][0]
    assert item["stage"] == "review"  # straight to the filled form: no separate document step
    assert mock_ats.SUBMISSIONS == []
    app_id = item["application_id"]
    notes = (await client.get("/api/v1/notifications", headers=h)).json()
    assert not any(n["title"].startswith("Review documents") for n in notes)

    wrong = await client.post(f"{URL}/{app_id}/send", headers=h, json={"preview_hash": "0" * 64})
    assert wrong.status_code == 409 and mock_ats.SUBMISSIONS == []

    good = await _hash(client, h, app_id)
    r = await client.post(f"{URL}/{app_id}/send", headers=h, json={"preview_hash": good})
    assert r.status_code == 202, r.text
    assert (await _overview(client, h))["items"][0]["stage"] == "sent"
    assert len(mock_ats.SUBMISSIONS) == 1
    again = await client.post(f"{URL}/{app_id}/send", headers=h, json={"preview_hash": good})
    assert again.status_code == 409
    second = await _apply(client, h, job_id)
    assert second["started"] == [] and "already have" in second["skipped"][0]["reason"]
    assert len(mock_ats.SUBMISSIONS) == 1


async def test_autonomous_without_auto_approval_still_waits_for_review(
        client: httpx.AsyncClient, ats_url: str) -> None:  # noqa: F811
    """Pressing Apply is not consent to send documents nobody has read."""
    auth = await _user_with_job(client, ats_url, "ez-2", mode="autonomous")
    h = auth["headers"]
    await _score(client, h)
    assert (await _overview(client, h))["sends_unseen"] is False
    await _apply(client, h, auth["job"]["id"])
    item = (await _overview(client, h))["items"][0]
    assert item["stage"] == "review" and mock_ats.SUBMISSIONS == []
    app_id = item["application_id"]
    await client.post(f"{URL}/{app_id}/send", headers=h,
                      json={"preview_hash": await _hash(client, h, app_id)})
    assert len(mock_ats.SUBMISSIONS) == 1


async def test_autonomous_with_auto_approval_sends_on_apply(
        client: httpx.AsyncClient, ats_url: str) -> None:  # noqa: F811
    auth = await _user_with_job(client, ats_url, "ez-3", mode="autonomous")
    h = auth["headers"]
    r = await client.put("/api/v1/automation", headers=h, json={
        "auto_approve_documents": True, "current_password": "correct horse battery"})
    assert r.status_code == 200, r.text
    await _score(client, h)
    assert (await _overview(client, h))["sends_unseen"] is True
    await _apply(client, h, auth["job"]["id"])
    assert (await _overview(client, h))["items"][0]["stage"] == "sent"
    assert len(mock_ats.SUBMISSIONS) == 1


async def test_question_answered_once_leads_to_review_even_in_autonomous_mode(
        client: httpx.AsyncClient, ats_url: str) -> None:  # noqa: F811
    auth = await _user_with_job(client, ats_url, "custom-ez", mode="autonomous")
    h = auth["headers"]
    await _score(client, h)
    await _apply(client, h, auth["job"]["id"])
    assert (await _overview(client, h))["items"][0]["stage"] == "question"
    for q in (await client.get("/api/v1/profile/questions", headers=h)).json():
        answer = q["options"][0] if q["options"] else "Because I like payments testing."
        r = await client.post("/api/v1/profile/questions/answer", headers=h,
                              json={"question_id": q["id"], "answer": answer})
        assert r.status_code == 200, r.text
    assert (await _overview(client, h))["items"][0]["stage"] == "review"
    assert mock_ats.SUBMISSIONS == []


async def test_answered_application_is_never_lost_from_the_page(
        client: httpx.AsyncClient, ats_url: str, monkeypatch: Any) -> None:  # noqa: F811
    """Between the answer and the worker picking it up, it shows as being worked on; if no
    worker ever does, the user can start it again."""
    from app.api.v1 import answers
    from app.services import easy_apply

    async def nobody(*_: Any) -> None:
        return None

    monkeypatch.setattr(answers, "_resume_all", nobody)
    auth = await _user_with_job(client, ats_url, "custom-lost")
    h = auth["headers"]
    await _score(client, h)
    await _apply(client, h, auth["job"]["id"])
    for q in (await client.get("/api/v1/profile/questions", headers=h)).json():
        await client.post("/api/v1/profile/questions/answer", headers=h, json={
            "question_id": q["id"], "answer": q["options"][0] if q["options"] else "Payments."})
    assert (await _overview(client, h))["items"][0]["stage"] == "working"
    monkeypatch.setattr(easy_apply, "SILENT_AFTER", timedelta(0))
    item = (await _overview(client, h))["items"][0]
    assert item["stage"] == "stopped" and item["can_retry"]
    monkeypatch.undo()


async def test_captcha_goes_to_the_user_and_applied_by_hand_clears_it(
        client: httpx.AsyncClient, ats_url: str) -> None:  # noqa: F811
    auth = await _user_with_job(client, ats_url, "captcha-ez")
    h = auth["headers"]
    await _score(client, h)
    await _apply(client, h, auth["job"]["id"])
    item = (await _overview(client, h))["items"][0]
    assert item["stage"] == "by_hand" and item["url"].endswith("captcha-ez")
    app = f"/api/v1/applications/{item['application_id']}"
    r = await client.patch(f"{app}/status", headers=h, json={"status": "applied"})
    assert r.status_code == 200 and r.json()["needs_you"] is False
    assert (await _overview(client, h))["items"][0]["stage"] == "sent"


async def test_batch_respects_daily_limit_and_skip_closes_an_application(
        client: httpx.AsyncClient, ats_url: str) -> None:  # noqa: F811
    auth = await _user_with_job(client, ats_url, "ez-a")
    h = auth["headers"]
    await _add_jobs(auth["user_id"], ats_url, _job("ez-a"), _job("ez-b", "QA Engineer"),
                    _job("ez-c", "SDET II"))
    await _score(client, h)
    await client.put("/api/v1/automation", headers=h, json={"daily_application_limit": 2})
    ids = [m["job_id"] for m in (await _overview(client, h))["matches"]]
    assert len(ids) == 3
    out = await _apply(client, h, *ids)
    assert len(out["started"]) == 2 and "limit of 2" in out["skipped"][0]["reason"]
    items = (await _overview(client, h))["items"]
    assert [i["stage"] for i in items] == ["review", "review"]

    r = await client.post(f"{URL}/{items[0]['application_id']}/skip", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "withdrawn"
    assert len((await _overview(client, h))["items"]) == 1
    waiting = (await client.get("/api/v1/applications?needs_you=true", headers=h)).json()
    assert [a["id"] for a in waiting] == [items[1]["application_id"]]
    assert mock_ats.SUBMISSIONS == []


async def test_unsupported_forms_are_marked_and_refused(
        client: httpx.AsyncClient, ats_url: str) -> None:  # noqa: F811
    auth = await ready_user(client, search=False)
    h = auth["headers"]
    await client.put("/api/v1/automation", headers=h, json={"automation_mode": "assisted"})
    await _add_jobs(auth["user_id"], "https://acme.wd5.myworkdayjobs.com", _job("wd-1"))
    await _score(client, h)
    match = (await _overview(client, h))["matches"][0]
    assert match["one_tap"] is False and "sign in" in match["by_hand_reason"]
    out = await _apply(client, h, match["job_id"])
    assert out["started"] == [] and out["skipped"][0]["reason"] == match["by_hand_reason"]


async def test_switches_and_isolation(client: httpx.AsyncClient, ats_url: str) -> None:  # noqa: F811
    auth = await _user_with_job(client, ats_url, "ez-iso", mode="research_only")
    h, body = auth["headers"], {"job_ids": [auth["job"]["id"]]}
    await _score(client, h)
    r = await client.post(URL, headers=h, json=body)
    assert r.status_code == 409 and "research-only" in r.text
    await client.put("/api/v1/automation", headers=h, json={"automation_mode": "assisted"})
    await client.post("/api/v1/automation/pause", headers=h)
    assert (await client.post(URL, headers=h, json=body)).status_code == 409
    await client.post("/api/v1/automation/resume", headers=h)
    await _apply(client, h, auth["job"]["id"])
    app_id = (await _overview(client, h))["items"][0]["application_id"]

    other = await ready_user(client, email="other@example.com", search=False)
    oh = other["headers"]
    assert (await _overview(client, oh))["items"] == []
    good = await _hash(client, h, app_id)
    assert (await client.post(f"{URL}/{app_id}/send", headers=oh,
                              json={"preview_hash": good})).status_code == 404
    assert (await client.post(f"{URL}/{app_id}/skip", headers=oh)).status_code == 404
    assert (await client.get(URL)).status_code == 401
    assert mock_ats.SUBMISSIONS == []


async def test_a_failed_application_can_be_skipped(
        client: httpx.AsyncClient, ats_url: str, owner_conn: Any) -> None:  # noqa: F811
    auth = await _user_with_job(client, ats_url, "ez-failed")
    h = auth["headers"]
    await _score(client, h)
    await _apply(client, h, auth["job"]["id"])
    app_id = (await _overview(client, h))["items"][0]["application_id"]
    owner_conn.execute("SELECT set_config('app.user_id', %s, false)", (auth["user_id"],))
    owner_conn.execute("UPDATE applications SET status = 'failed' WHERE id = %s", (app_id,))
    assert (await client.post(f"{URL}/{app_id}/skip", headers=h)).json()["status"] == "closed"
    assert (await _overview(client, h))["items"] == []


async def test_a_run_that_stops_says_why_and_can_be_tried_again(
        client: httpx.AsyncClient, ats_url: str, monkeypatch: Any) -> None:  # noqa: F811
    from app.api.deps import get_browser_factory
    from app.main import app

    def broken() -> Any:
        raise RuntimeError("no browser")

    auth = await _user_with_job(client, ats_url, "ez-retry")
    h = auth["headers"]
    await _score(client, h)
    app.dependency_overrides[get_browser_factory] = lambda: broken
    await _apply(client, h, auth["job"]["id"])
    item = (await _overview(client, h))["items"][0]
    assert item["stage"] == "stopped" and item["can_retry"]
    assert "Nothing was submitted" in item["detail"]
    app.dependency_overrides.pop(get_browser_factory)
    assert (await _apply(client, h, auth["job"]["id"]))["started"]
    assert (await _overview(client, h))["items"][0]["stage"] == "review"
