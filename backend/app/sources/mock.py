"""A mock job source for development and tests: realistic jobs from fictional companies.

Its apply URLs point at the mock application site (Phase 6), never at a real employer.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar

from app.sources.base import CompanyRef, NormalizedJob, SearchQuery, SourceResult
from app.sources.normalize import detect_employment_type, detect_remote, html_to_text

DATA = Path(__file__).with_name("mock_data.json")


class MockAdapter:
    kind: ClassVar[str] = "mock"
    display_name: ClassVar[str] = "Mock job board (development)"
    terms_note: ClassVar[str] = "Fictional data for local development and automated tests."

    def __init__(
        self,
        apply_base_url: str = "http://localhost:8100",
        jobs: list[dict[str, Any]] | None = None,
        now: datetime | None = None,
    ) -> None:
        self.apply_base_url = apply_base_url.rstrip("/")
        self.raw_jobs = jobs if jobs is not None else json.loads(DATA.read_text())
        self.now = now

    async def search(self, query: SearchQuery) -> SourceResult:
        now = self.now or datetime.now(UTC)
        result = SourceResult()
        for raw in self.raw_jobs:
            result.jobs.append(self.normalize(raw, now))
        result.complete_boards = sorted({raw["token"] for raw in self.raw_jobs})
        return result

    def normalize(self, raw: dict[str, Any], now: datetime) -> NormalizedJob:
        text = html_to_text(raw["description"])
        salary = raw.get("salary") or [None, None]
        url = f"{self.apply_base_url}/{raw['token']}/jobs/{raw['id']}"
        return NormalizedJob(
            source=self.kind,
            source_job_id=raw["id"],
            company_name=raw["company"],
            company_board_token=raw["token"],
            title=raw["title"],
            location=raw["location"],
            remote_type=detect_remote(raw["location"], raw["title"]),
            employment_type=detect_employment_type(raw.get("employment"), raw["title"]),
            salary_min=salary[0],
            salary_max=salary[1],
            salary_currency="USD" if salary[0] else None,
            description_html=raw["description"],
            description_text=text,
            canonical_url=url,
            apply_url=url,
            posted_at=now - timedelta(hours=raw["hours_ago"]),
            ats_type="mock",
            complete_feed=True,
        )


def mock_company_refs() -> list[CompanyRef]:
    raw = json.loads(DATA.read_text())
    return [CompanyRef(name=r["company"], board_token=r["token"]) for r in raw]
