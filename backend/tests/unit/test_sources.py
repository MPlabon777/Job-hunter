import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from app.sources.adzuna import AdzunaAdapter
from app.sources.ashby import AshbyAdapter
from app.sources.base import CompanyRef, SearchQuery
from app.sources.greenhouse import GreenhouseAdapter
from app.sources.http import SourceHttp
from app.sources.lever import LeverAdapter
from app.sources.mock import MockAdapter
from app.sources.normalize import (
    dedup_key,
    detect_employment_type,
    detect_remote,
    extract_salary,
    extract_skills,
    html_to_text,
    title_matches,
)
from app.sources.titles import expand_titles

FIX = Path(__file__).parents[1] / "fixtures" / "sources"


def _transport(routes: dict[str, httpx.Response]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        for prefix, response in routes.items():
            if str(request.url).startswith(prefix):
                return response
        return httpx.Response(404, json={"error": "not found"})

    return httpx.MockTransport(handler)


def _http(routes: dict[str, httpx.Response]) -> SourceHttp:
    return SourceHttp(per_minute=6000, transport=_transport(routes), base_delay=0.0)


async def test_greenhouse_normalizes_and_flags_invalid_boards() -> None:
    http = _http({"https://boards-api.greenhouse.io/v1/boards/examplepay/jobs":
                  httpx.Response(200, json=json.loads((FIX / "greenhouse_jobs.json").read_text()))})
    result = await GreenhouseAdapter(http).search(SearchQuery(companies=[
        CompanyRef(name="ExamplePay", board_token="examplepay"),
        CompanyRef(name="Gone", board_token="gone-co"),
    ]))
    assert result.invalid_boards == ["gone-co"]
    assert result.complete_boards == ["examplepay"]
    assert len(result.jobs) == 2  # the record without a title is dropped
    job = result.jobs[0]
    assert job.title == "Software Engineer in Test" and job.remote_type == "remote"
    assert job.employment_type == "full_time"
    assert job.salary_min == Decimal(120000) and job.salary_max == Decimal(150000)
    assert "Playwright" in (job.description_text or "") and "<" not in (job.description_text or "")
    assert job.posted_at == datetime(2026, 12, 11, 14, 0, tzinfo=UTC)
    assert job.ats_type == "greenhouse" and str(job.apply_url) == str(job.canonical_url)


async def test_lever_normalizes() -> None:
    http = _http({"https://api.lever.co/v0/postings/examplestream":
                  httpx.Response(200, json=json.loads((FIX / "lever_postings.json").read_text()))})
    result = await LeverAdapter(http).search(SearchQuery(companies=[
        CompanyRef(name="ExampleStream", board_token="examplestream")]))
    job = result.jobs[0]
    assert job.remote_type == "hybrid" and job.location == "Atlanta, GA"
    assert job.salary_min == 100000 and "Selenium and Java" in (job.description_text or "")
    assert str(job.apply_url).endswith("/apply")


async def test_ashby_normalizes_and_flags_invalid_boards() -> None:
    http = _http({"https://api.ashbyhq.com/posting-api/job-board/exampleco":
                  httpx.Response(200, json=json.loads((FIX / "ashby_board.json").read_text()))})
    result = await AshbyAdapter(http).search(SearchQuery(companies=[
        CompanyRef(name="ExampleCo", board_token="exampleco"),
        CompanyRef(name="Gone", board_token="gone-co")]))
    assert result.invalid_boards == ["gone-co"] and result.complete_boards == ["exampleco"]
    assert len(result.jobs) == 2  # the unlisted job and the one without a title are dropped
    sdet, qa = result.jobs
    assert sdet.title == "Senior SDET" and sdet.remote_type == "hybrid"
    assert sdet.location == "New York, United States; Remote - US, United States"
    assert sdet.employment_type == "full_time" and sdet.ats_type == "ashby"
    assert sdet.salary_min == Decimal(140000) and sdet.salary_max == Decimal(170000)
    assert sdet.salary_currency == "USD"
    assert sdet.posted_at == datetime(2026, 12, 22, 15, 0, tzinfo=UTC)
    assert str(sdet.apply_url).endswith("/application")
    assert qa.location == "Bengaluru, India" and qa.remote_type == "remote"
    assert qa.employment_type == "contract" and qa.salary_min is None
    assert str(qa.apply_url) == str(qa.canonical_url)


async def test_adzuna_requires_keys_and_ignores_predicted_salary() -> None:
    http = _http({"https://api.adzuna.com/":
                  httpx.Response(200, json=json.loads((FIX / "adzuna_search.json").read_text()))})
    missing = await AdzunaAdapter(http, "", "").search(SearchQuery(titles=["SDET"]))
    assert missing.jobs == [] and "not set" in missing.errors[0]
    result = await AdzunaAdapter(http, "id", "key").search(SearchQuery(titles=["SDET"]))
    first, second = result.jobs
    assert first.title == "Software Engineer in Test" and first.salary_min is None
    assert second.salary_min == 70000 and second.employment_type == "contract"
    assert first.apply_url is None and not first.complete_feed


async def test_http_retries_429_then_succeeds() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(200, json={"ok": True})

    http = SourceHttp(per_minute=6000, transport=httpx.MockTransport(handler), base_delay=0.0)
    assert await http.get_json("https://example.test/x") == {"ok": True}
    assert calls["n"] == 2


async def test_http_does_not_retry_forbidden() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(403)

    http = SourceHttp(per_minute=6000, transport=httpx.MockTransport(handler), base_delay=0.0)
    with pytest.raises(httpx.HTTPStatusError):
        await http.get_json("https://example.test/x")
    assert calls["n"] == 1


async def test_mock_adapter_points_at_mock_ats() -> None:
    result = await MockAdapter("http://mock-ats:8100").search(SearchQuery())
    assert len(result.jobs) == 10
    assert all(str(j.apply_url).startswith("http://mock-ats:8100/") for j in result.jobs)


def test_normalization_helpers() -> None:
    assert html_to_text("&lt;p&gt;Hi &amp;amp; bye&lt;/p&gt;") == "Hi & bye"
    assert detect_remote("Remote - US") == "remote"
    assert detect_remote("Atlanta (Hybrid)") == "hybrid"
    assert detect_employment_type("6-month contract") == "contract"
    assert extract_salary("Pay: $95k - $120k per year") == (Decimal(95000), Decimal(120000))
    assert extract_salary("$20 - $30 per hour") == (None, None)
    skills = extract_skills("Playwright, PyTest and REST Assured; Java and C# too")
    assert {"Playwright", "PyTest", "REST Assured", "Java", "C#"} <= set(skills)
    assert "JavaScript" not in skills
    assert dedup_key("ExamplePay Inc.", "Sr. Software Engineer in Test", "Remote - US") == \
        dedup_key("examplepay", "Sr Software Engineer in Test (Remote)", "remote US")


def test_title_expansion_and_matching() -> None:
    titles = expand_titles(["SDET"])
    assert "Software Engineer in Test" in titles and "QA Automation Engineer" in titles
    assert title_matches("Senior Software Engineer in Test", titles)
    assert title_matches("SDET - AI Evaluation", titles)
    assert not title_matches("Account Executive", titles)
    assert not title_matches("Staff Software Engineer, Payments", titles)
