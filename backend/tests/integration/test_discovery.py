import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from app.db.session import get_sessionmaker
from app.services.discovery import run_discovery
from app.sources.adzuna import AdzunaAdapter
from app.sources.greenhouse import GreenhouseAdapter
from app.sources.http import SourceHttp
from app.sources.mock import MockAdapter
from tests.conftest import register_and_login

FIX = Path(__file__).parents[1] / "fixtures" / "sources"
NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


async def _setup_user(client: httpx.AsyncClient, titles: list[str] | None = None) -> dict:  # type: ignore[type-arg]
    auth = await register_and_login(client)
    await client.put("/api/v1/preferences", headers=auth["headers"],
                     json={"target_titles": titles or ["SDET"], "freshness_days": 7})
    return auth


async def _run(user_id: str, adapters: dict, now: datetime = NOW):  # type: ignore[no-untyped-def,type-arg]
    async with get_sessionmaker()() as session:
        summary = await run_discovery(session, uuid.UUID(user_id), adapters, now=now)
        await session.commit()
        return summary


async def test_discovery_with_mock_source(client: httpx.AsyncClient) -> None:
    auth = await _setup_user(client, ["SDET", "QA Engineer"])
    summary = await _run(auth["user_id"], {"mock": MockAdapter("http://mock-ats.test", now=NOW)})
    assert summary.status == "succeeded"
    assert summary.jobs_seen == 10 and summary.jobs_new == 10
    # Account exec and staff SWE are off-target. Proseware's QA role is 16 days old: past the
    # 7-day limit, so it is listed to browse and not counted as new for the user.
    assert summary.skipped_reasons == {"title_not_targeted": 2}
    assert summary.sources["mock"]["older"] == 1
    assert summary.relevant_new_for_user == 7

    jobs = (await client.get("/api/v1/jobs", headers=auth["headers"])).json()
    assert len(jobs) == 8
    assert [j["posted_at"] for j in jobs] == sorted((j["posted_at"] for j in jobs), reverse=True)
    assert all(j["source"] == "mock" and j["discovered_at"] for j in jobs)
    titles = {j["title"] for j in jobs}
    assert "Account Executive" not in titles and "Senior QA Engineer" in titles

    second = await _run(auth["user_id"], {"mock": MockAdapter("http://mock-ats.test", now=NOW)},
                        now=NOW + timedelta(minutes=45))
    assert second.jobs_new == 0 and second.relevant_new_for_user == 0  # idempotent


async def test_job_disappearing_from_feed_is_closed(client: httpx.AsyncClient) -> None:
    auth = await _setup_user(client)
    data = json.loads((Path("app/sources/mock_data.json")).read_text())
    await _run(auth["user_id"], {"mock": MockAdapter("http://m", jobs=data, now=NOW)})
    remaining = [j for j in data if j["id"] != "nw-101"]
    later = NOW + timedelta(hours=1)
    summary = await _run(auth["user_id"], {"mock": MockAdapter("http://m", jobs=remaining,
                                                               now=later)}, now=later)
    assert summary.jobs_closed == 1
    jobs = (await client.get("/api/v1/jobs", headers=auth["headers"])).json()
    assert "Senior SDET" not in {j["title"] for j in jobs}
    closed = (await client.get("/api/v1/jobs?include_closed=true",
                               headers=auth["headers"])).json()
    assert any(j["title"] == "Senior SDET" and j["status"] == "closed" for j in closed)


async def test_cross_source_duplicate_prefers_employer_feed(client: httpx.AsyncClient) -> None:
    auth = await _setup_user(client)
    await client.post("/api/v1/watchlist", headers=auth["headers"],
                      json={"name": "ExamplePay", "ats_type": "greenhouse",
                            "board_token": "examplepay"})

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "greenhouse" in url:
            return httpx.Response(200, json=json.loads((FIX / "greenhouse_jobs.json").read_text()))
        return httpx.Response(200, json=json.loads((FIX / "adzuna_search.json").read_text()))

    http = SourceHttp(per_minute=6000, transport=httpx.MockTransport(handler), base_delay=0)
    # Aggregator first, employer feed second: the employer copy must become canonical.
    await _run(auth["user_id"], {"adzuna": AdzunaAdapter(http, "id", "key")})
    jobs = (await client.get("/api/v1/jobs", headers=auth["headers"])).json()
    assert [j["source"] for j in jobs if j["title"] == "Software Engineer in Test"] == ["adzuna"]

    summary = await _run(auth["user_id"], {"greenhouse": GreenhouseAdapter(http)},
                         now=NOW + timedelta(minutes=5))
    assert summary.sources["greenhouse"]["new"] == 2
    jobs = (await client.get("/api/v1/jobs", headers=auth["headers"])).json()
    sdet = [j for j in jobs if j["title"] == "Software Engineer in Test"]
    assert [j["source"] for j in sdet] == ["greenhouse"]
    detail = (await client.get(f"/api/v1/jobs/{sdet[0]['id']}", headers=auth["headers"])).json()
    assert detail["duplicates"] == [{"source": "adzuna",
                                     "url": "https://www.adzuna.com/land/ad/5012345678"}]
    assert detail["salary_min"] == "120000.00"
    assert "Playwright" in detail["required_skills"]


async def test_invalid_board_is_marked_and_other_sources_continue(
    client: httpx.AsyncClient,
) -> None:
    auth = await _setup_user(client)
    await client.post("/api/v1/watchlist", headers=auth["headers"],
                      json={"name": "Gone Co", "ats_type": "greenhouse", "board_token": "gone"})
    http = SourceHttp(per_minute=6000, base_delay=0,
                      transport=httpx.MockTransport(lambda r: httpx.Response(404)))

    class Broken:
        kind = "lever"

        async def search(self, query):  # type: ignore[no-untyped-def]
            raise RuntimeError("boom")

    summary = await _run(auth["user_id"], {
        "greenhouse": GreenhouseAdapter(http),
        "mock": MockAdapter("http://m", now=NOW),
    })
    assert summary.invalid_boards == ["greenhouse:gone"]
    assert summary.relevant_new_for_user == 7  # SDET expansion: 7 of 10 mock titles
    watch = (await client.get("/api/v1/watchlist", headers=auth["headers"])).json()
    assert watch[0]["board_status"] == "invalid"


async def test_needs_titles_and_respects_exclusions(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    summary = await _run(auth["user_id"], {"mock": MockAdapter("http://m", now=NOW)})
    assert summary.status == "needs_preferences"
    await client.put("/api/v1/preferences", headers=auth["headers"],
                     json={"target_titles": ["SDET"], "excluded_companies": ["Litware AI"]})
    summary = await _run(auth["user_id"], {"mock": MockAdapter("http://m", now=NOW)})
    assert summary.skipped_reasons.get("company_excluded") == 1


async def test_search_api_runs_inline_and_lists_runs(client: httpx.AsyncClient) -> None:
    auth = await _setup_user(client)
    r = await client.post("/api/v1/searches", headers=auth["headers"])
    assert r.status_code == 202 and r.json()["summary"]["jobs_seen"] == 10
    runs = (await client.get("/api/v1/searches", headers=auth["headers"])).json()
    assert len(runs) == 1 and runs[0]["status"] == "succeeded"


async def test_job_state_and_company_exclusion(client: httpx.AsyncClient) -> None:
    auth = await _setup_user(client)
    await client.post("/api/v1/searches", headers=auth["headers"])
    jobs = (await client.get("/api/v1/jobs", headers=auth["headers"])).json()
    first = jobs[0]
    r = await client.patch(f"/api/v1/jobs/{first['id']}/state", headers=auth["headers"],
                           json={"state": "shortlisted"})
    assert r.json() == {"state": "shortlisted"}
    shortlisted = (await client.get("/api/v1/jobs?state=shortlisted",
                                    headers=auth["headers"])).json()
    assert [j["id"] for j in shortlisted] == [first["id"]]


async def test_other_users_do_not_see_my_jobs(client: httpx.AsyncClient) -> None:
    alice = await _setup_user(client)
    await client.post("/api/v1/searches", headers=alice["headers"])
    job_id = (await client.get("/api/v1/jobs", headers=alice["headers"])).json()[0]["id"]
    bob = await register_and_login(client, "bob@example.com")
    assert (await client.get("/api/v1/jobs", headers=bob["headers"])).json() == []
    assert (await client.get(f"/api/v1/jobs/{job_id}", headers=bob["headers"])).status_code == 404


async def test_seed_watchlist(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    r = await client.post("/api/v1/watchlist/seed", headers=auth["headers"])
    assert r.json()["added"] == 40
    r = await client.post("/api/v1/watchlist/seed", headers=auth["headers"])
    assert r.json()["added"] == 0


async def test_worker_task_body_runs_discovery(client: httpx.AsyncClient) -> None:
    from app.workers.tasks import _discover

    auth = await _setup_user(client)
    result = await _discover(auth["user_id"], "scheduled")
    assert result["status"] == "succeeded" and result["jobs_seen"] == 10
    await client.post("/api/v1/automation/pause", headers=auth["headers"])
    result = await _discover(auth["user_id"], "scheduled")
    assert result["status"] == "skipped_paused"
