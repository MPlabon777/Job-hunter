"""The home page's job list: never empty while there are jobs, and honest about the rules."""

import uuid
from typing import Any

import httpx

from app.api.deps import get_llm_provider
from app.db.session import get_sessionmaker
from app.main import app
from app.services.easy_apply import by_hand_reason
from app.sources.mock import MockAdapter
from mock_sites import ats as mock_ats
from tests.conftest import act_as, register_and_login
from tests.integration.agent_helpers import ready_user
from tests.integration.test_application_agent import (  # noqa: F401  (fixtures)
    _job,
    _user_with_job,
    ats_url,
    reset_ats,
)
from tests.integration.test_automation import _picks, _set_automation
from tests.integration.test_easy_apply import URL, _add_jobs, _apply, _hash, _overview, _score


async def _feed(client: httpx.AsyncClient, h: dict[str, str]) -> dict[str, Any]:
    r = await client.get(f"{URL}/jobs", headers=h)
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


async def _search(user_id: str, *jobs: dict[str, Any]) -> None:
    """A search the way the app runs it, scoring included."""
    from app.agents.orchestrator.discovery_flow import discover_and_score

    llm = app.dependency_overrides.get(get_llm_provider, get_llm_provider)()
    async with get_sessionmaker()() as session:
        await discover_and_score(session, uuid.UUID(user_id),
                                 {"mock": MockAdapter("http://localhost:8100", jobs=list(jobs))},
                                 llm, trigger="scheduled")
        await session.commit()


async def test_older_jobs_are_listed_and_scored_but_never_picked(
        client: httpx.AsyncClient) -> None:
    auth = await ready_user(client, search=False)
    h, uid = auth["headers"], auth["user_id"]
    await _set_automation(client, h, automation_mode="assisted", auto_prepare_applications=True,
                          max_auto_prepare_per_run=20, daily_application_limit=20)
    await _search(uid, _job("new"), {**_job("ten", "QA Engineer"), "hours_ago": 24 * 10},
                  {**_job("old", "SDET"), "hours_ago": 24 * 40})
    feed = await _feed(client, h)
    assert [(j["title"], bool(j["outside"])) for j in feed["jobs"]] == [
        ("Senior SDET", False), ("QA Engineer", True)]  # 40 days is too old to list at all
    ten = feed["jobs"][1]
    assert ten["outside"] == ["Posted 10 days ago, your limit is 7"]
    assert ten["score"] is not None and ten["posted_at"]
    assert [str(p) for p in await _picks(uid)] == [feed["jobs"][0]["job_id"]]
    assert [m["title"] for m in (await _overview(client, h))["matches"]] == ["Senior SDET"]
    assert feed["last_search"]["seen"] == 3 and feed["last_search"]["new"] == 1


async def test_each_missed_rule_is_named(client: httpx.AsyncClient, owner_conn: Any) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    before = await _feed(client, h)
    a, b, c, d = [j["job_id"] for j in before["jobs"] if not j["outside"]][:4]
    owner_conn.execute("UPDATE job_postings SET location = 'Austin, TX'")
    owner_conn.execute("UPDATE job_postings SET location = 'Bangalore, IN' WHERE id = %s", (a,))
    owner_conn.execute("UPDATE job_postings SET posted_at = NULL WHERE id = %s", (b,))
    owner_conn.execute("UPDATE job_postings SET title = 'Hardware Test Engineer' WHERE id = %s",
                       (c,))
    act_as(owner_conn, auth["user_id"])
    owner_conn.execute("DELETE FROM job_matches WHERE job_posting_id = %s", (d,))
    r = await client.put("/api/v1/preferences", headers=h, json={
        "us_jobs_only": True, "require_posting_date": True,
        "excluded_title_words": ["hardware"]})
    assert r.status_code == 200, r.text
    after = {j["job_id"]: j for j in (await _feed(client, h))["jobs"]}
    assert after[a]["outside"] == ["The location does not say it is in the US"]
    assert after[b]["outside"] == ["The posting has no date"] and after[b]["posted_at"] is None
    assert after[c]["outside"] == ["The title has a word you skip"]
    assert after[d]["score"] is not None  # a job without a score gets one when the list loads

    await client.put("/api/v1/preferences", headers=h, json={"min_match_score": 100})
    feed = (await _feed(client, h))["jobs"]
    assert feed and all(j["outside"] for j in feed)  # stricter rules never empty the page
    r = await client.patch(f"/api/v1/jobs/{a}/state", headers=h, json={"state": "dismissed"})
    assert r.status_code == 200
    assert a not in {j["job_id"] for j in (await _feed(client, h))["jobs"]}


async def test_applying_outside_the_rules_waits_for_send_even_when_autonomous(
        client: httpx.AsyncClient, ats_url: str) -> None:  # noqa: F811
    auth = await _user_with_job(client, ats_url, "feed-1", mode="autonomous")
    h = auth["headers"]
    r = await client.put("/api/v1/automation", headers=h, json={
        "auto_approve_documents": True, "current_password": "correct horse battery"})
    assert r.status_code == 200, r.text
    await _add_jobs(auth["user_id"], ats_url, _job("feed-1"),
                    {**_job("feed-2", "QA Engineer"), "hours_ago": 24 * 12})
    await _score(client, h)
    feed = {j["title"]: j for j in (await _feed(client, h))["jobs"]}
    old = feed["QA Engineer"]
    assert old["outside"] and old["one_tap"]

    out = await _apply(client, h, old["job_id"])
    assert out["started"] == out["review_first"] == [old["job_id"]], out
    item = (await _overview(client, h))["items"][0]
    assert item["stage"] == "review" and mock_ats.SUBMISSIONS == []
    app_id = item["application_id"]
    r = await client.post(f"{URL}/{app_id}/send", headers=h,
                          json={"preview_hash": await _hash(client, h, app_id)})
    assert r.status_code == 202, r.text
    assert len(mock_ats.SUBMISSIONS) == 1

    # The same person can ask to check a job inside their rules first, too.
    r = await client.post(URL, headers=h, json={
        "job_ids": [auth["job"]["id"]], "review_first": True})
    assert r.json()["review_first"] == [auth["job"]["id"]]
    items = {i["title"]: i["stage"] for i in (await _overview(client, h))["items"]}
    assert items == {"QA Engineer": "sent", "Senior SDET": "review"}
    assert len(mock_ats.SUBMISSIONS) == 1
    assert (await _feed(client, h))["jobs"] == []  # both have an application now


async def test_a_question_does_not_lose_the_wish_to_check_first(
        client: httpx.AsyncClient, ats_url: str) -> None:  # noqa: F811
    auth = await _user_with_job(client, ats_url, "custom-feed", mode="autonomous")
    h = auth["headers"]
    await client.put("/api/v1/automation", headers=h, json={
        "auto_approve_documents": True, "current_password": "correct horse battery"})
    await _score(client, h)
    await client.post(URL, headers=h, json={"job_ids": [auth["job"]["id"]],
                                            "review_first": True})
    assert (await _overview(client, h))["items"][0]["stage"] == "question"
    for q in (await client.get("/api/v1/profile/questions", headers=h)).json():
        answer = q["options"][0] if q["options"] else "Because I like payments testing."
        await client.post("/api/v1/profile/questions/answer", headers=h,
                          json={"question_id": q["id"], "answer": answer})
    assert (await _overview(client, h))["items"][0]["stage"] == "review"
    assert mock_ats.SUBMISSIONS == []


async def _autonomous(client: httpx.AsyncClient, h: dict[str, str]) -> None:
    r = await client.put("/api/v1/automation", headers=h, json={
        "automation_mode": "autonomous", "auto_approve_documents": True,
        "current_password": "correct horse battery"})
    assert r.status_code == 200, r.text


async def test_nothing_that_runs_again_forgets_the_promised_check(
        client: httpx.AsyncClient, ats_url: str) -> None:  # noqa: F811
    auth = await _user_with_job(client, ats_url, "again-1", mode="autonomous")
    h, job_id = auth["headers"], auth["job"]["id"]
    await _autonomous(client, h)
    await _score(client, h)
    # The page showed this job as outside the rules; by now the server would send it unseen.
    r = await client.post(URL, headers=h, json={"job_ids": [job_id], "check": [job_id]})
    assert r.json()["review_first"] == [job_id]
    assert (await _overview(client, h))["items"][0]["stage"] == "review"

    # The autopilot's own run, queued before the tap, starts it over without knowing.
    r = await client.post(f"/api/v1/jobs/{job_id}/applications", headers=h,
                          json={"use_llm": False})
    assert r.status_code == 202 and r.json()["status"] == "awaiting_document_approval"
    assert mock_ats.SUBMISSIONS == []


async def test_a_retry_keeps_the_promised_check(
        client: httpx.AsyncClient, ats_url: str, owner_conn: Any) -> None:  # noqa: F811
    auth = await _user_with_job(client, ats_url, "again-2", mode="autonomous")
    h, job_id = auth["headers"], auth["job"]["id"]
    await _autonomous(client, h)
    await _score(client, h)
    await client.post(URL, headers=h, json={"job_ids": [job_id], "review_first": True})
    for status in ("failed", "ready_to_submit"):  # stopped before, and after, the documents
        act_as(owner_conn, auth["user_id"])
        owner_conn.execute("UPDATE approval_requests SET status = 'superseded'")
        owner_conn.execute("UPDATE applications SET status = %s, locked_until = NULL", (status,))
        owner_conn.execute(
            "INSERT INTO application_events (id, user_id, application_id, to_status, actor, "
            "evidence, created_at) SELECT gen_random_uuid(), user_id, id, status, 'test', "
            "'{\"stopped\": \"test\"}', now() FROM applications")
        out = await _apply(client, h, job_id)  # Try again sends no flag
        assert out["started"] == out["review_first"] == [job_id], out
        assert (await _overview(client, h))["items"][0]["stage"] == "review"
        assert mock_ats.SUBMISSIONS == []


async def test_preparing_against_the_rules_is_never_sent_unseen(
        client: httpx.AsyncClient, ats_url: str) -> None:  # noqa: F811
    auth = await _user_with_job(client, ats_url, "force-1", mode="autonomous")
    h = auth["headers"]
    await _autonomous(client, h)
    r = await client.post(f"/api/v1/jobs/{auth['job']['id']}/applications", headers=h,
                          json={"use_llm": False, "force": True})
    assert r.status_code == 202 and r.json()["status"] == "awaiting_document_approval"
    assert mock_ats.SUBMISSIONS == []


async def test_scores_follow_the_profile_and_the_rules(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    before = {j["job_id"]: j for j in (await _feed(client, h))["jobs"]}
    job = next(j for j in before.values() if j["not_shown"])
    skill = job["not_shown"][0]
    r = await client.post("/api/v1/profile/facts", headers=h, json={
        "kind": "skill", "payload": {"category": "Added", "items": [skill]}})
    assert r.status_code in (200, 201), r.text
    after = {j["job_id"]: j for j in (await _feed(client, h))["jobs"]}[job["job_id"]]
    assert skill in after["matched"] and skill not in after["not_shown"]
    assert after["score"] >= job["score"]

    await client.put("/api/v1/preferences", headers=h, json={"min_salary": 900000})
    strict = (await _feed(client, h))["jobs"]
    await client.put("/api/v1/preferences", headers=h, json={"min_salary": None})
    relaxed = (await _feed(client, h))["jobs"]
    # Old reasons do not linger once the rule is gone.
    assert sum(bool(j["outside"]) for j in relaxed) <= sum(bool(j["outside"]) for j in strict)


async def test_not_interested_can_be_found_again(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    job = (await _feed(client, h))["jobs"][0]
    await client.patch(f"/api/v1/jobs/{job['job_id']}/state", headers=h,
                       json={"state": "dismissed"})
    hidden = (await client.get(f"{URL}/jobs?hidden=true", headers=h)).json()["jobs"]
    assert [j["job_id"] for j in hidden] == [job["job_id"]]
    one = (await client.get(f"{URL}/jobs?company_id={job['company_id']}", headers=h)).json()
    assert job["job_id"] not in {j["job_id"] for j in one["jobs"]}
    await client.patch(f"/api/v1/jobs/{job['job_id']}/state", headers=h, json={"state": "new"})
    one = (await client.get(f"{URL}/jobs?company_id={job['company_id']}", headers=h)).json()
    assert {j["company_id"] for j in one["jobs"]} == {job["company_id"]}


async def test_someone_elses_jobs_stay_theirs(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    mine = (await _feed(client, auth["headers"]))["jobs"][0]
    other = await register_and_login(client, email="other@example.com")
    empty = await _feed(client, other["headers"])
    assert empty["jobs"] == [] and empty["last_search"] is None
    await client.put("/api/v1/automation", headers=other["headers"],
                     json={"automation_mode": "assisted"})
    out = await _apply(client, other["headers"], mine["job_id"])
    assert out["started"] == [] and len(out["skipped"]) == 1


async def test_applied_on_their_site_is_tracked_and_leaves_the_list(
        client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    job = (await _feed(client, h))["jobs"][0]
    other = await register_and_login(client, email="other@example.com")
    r = await client.post(f"{URL}/jobs/{job['job_id']}/applied", headers=other["headers"])
    assert r.status_code == 404
    r = await client.post(f"{URL}/jobs/{job['job_id']}/applied", headers=h)
    assert r.status_code == 200, r.text
    assert job["job_id"] not in {j["job_id"] for j in (await _feed(client, h))["jobs"]}
    apps = (await client.get("/api/v1/applications", headers=h)).json()
    assert [(a["job_posting_id"], a["status"]) for a in apps] == [(job["job_id"], "applied")]


def test_unsupported_sites_say_so() -> None:
    assert "sign in" in (by_hand_reason("https://acme.wd1.myworkdayjobs.com/x/job/1") or "")
