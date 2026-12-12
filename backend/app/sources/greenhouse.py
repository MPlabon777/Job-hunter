"""Greenhouse Job Board API (public, read-only, no authentication).

Docs: https://developers.greenhouse.io/job-board.html
GET https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true
Only the application POST needs the employer's key, so this adapter only reads.
"""

from typing import Any, ClassVar

import httpx

from app.core.logging import get_logger
from app.sources.base import CompanyRef, NormalizedJob, SearchQuery, SourceResult
from app.sources.http import SourceHttp
from app.sources.normalize import (
    detect_employment_type,
    detect_remote,
    extract_salary,
    html_to_text,
    parse_timestamp,
)

log = get_logger(__name__)
API = "https://boards-api.greenhouse.io/v1/boards"


class GreenhouseAdapter:
    kind: ClassVar[str] = "greenhouse"
    display_name: ClassVar[str] = "Greenhouse job boards"
    terms_note: ClassVar[str] = (
        "Official public Job Board API; read-only GETs need no key. Poll each board at most "
        "every 30 minutes. Applications go through the employer's hosted form."
    )

    def __init__(self, http: SourceHttp) -> None:
        self.http = http

    async def search(self, query: SearchQuery) -> SourceResult:
        result = SourceResult()
        for company in query.companies:
            try:
                data = await self.http.get_json(
                    f"{API}/{company.board_token}/jobs", params={"content": "true"}
                )
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 404:
                    result.invalid_boards.append(company.board_token)
                else:
                    result.errors.append(f"{company.board_token}: HTTP {exc.response.status_code}")
                continue
            except (httpx.HTTPError, ValueError) as exc:
                result.errors.append(f"{company.board_token}: {type(exc).__name__}")
                continue
            for raw in data.get("jobs", []):
                job = self.normalize(raw, company)
                if job:
                    result.jobs.append(job)
            result.complete_boards.append(company.board_token)
        return result

    def normalize(self, raw: dict[str, Any], company: CompanyRef) -> NormalizedJob | None:
        url = raw.get("absolute_url")
        if not url or not raw.get("id") or not raw.get("title"):
            return None
        description_html = raw.get("content") or ""
        text = html_to_text(description_html)
        location = (raw.get("location") or {}).get("name")
        metadata = " ".join(
            str(m.get("value")) for m in raw.get("metadata") or [] if m.get("value")
        )
        low, high = extract_salary(text)
        return NormalizedJob(
            source=self.kind,
            source_job_id=str(raw["id"]),
            company_name=raw.get("company_name") or company.name,
            company_board_token=company.board_token,
            title=raw["title"].strip(),
            location=location,
            remote_type=detect_remote(location, raw["title"], metadata),
            employment_type=detect_employment_type(metadata, raw["title"], text[:2000]),
            salary_min=low,
            salary_max=high,
            salary_currency="USD" if low else None,
            description_html=description_html or None,
            description_text=text or None,
            canonical_url=url,
            apply_url=url,
            posted_at=parse_timestamp(raw.get("first_published") or raw.get("updated_at")),
            ats_type="greenhouse",
            complete_feed=True,
        )
