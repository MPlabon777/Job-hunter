"""Workable public job widget API (read-only, no authentication).

GET https://apply.workable.com/api/v1/widget/accounts/{account}?details=true lists an
account's published jobs with their description. It is the feed behind Workable's
embeddable careers widget. Applying goes through the employer's hosted form at
apply.workable.com.
"""

from datetime import UTC, datetime
from typing import Any, ClassVar

import httpx

from app.sources.base import CompanyRef, NormalizedJob, SearchQuery, SourceResult
from app.sources.http import SourceHttp
from app.sources.normalize import detect_employment_type, detect_remote, html_to_text

API = "https://apply.workable.com/api/v1/widget/accounts"
EMPLOYMENT = {"full-time": "full_time", "part-time": "part_time", "contract": "contract",
              "temporary": "temporary", "internship": "internship"}


def _date(value: Any) -> datetime | None:
    """Workable gives dates as YYYY-MM-DD."""
    try:
        return datetime.fromisoformat(str(value)[:10]).replace(tzinfo=UTC)
    except ValueError:
        return None


def _join(*parts: Any) -> str:
    return ", ".join(str(p) for p in parts if p)


def _location(raw: dict[str, Any]) -> str | None:
    places = [_join(loc.get("city"), loc.get("region"), loc.get("country"))
              for loc in raw.get("locations") or []
              if isinstance(loc, dict) and not loc.get("hidden")]
    if not places:
        places = [_join(raw.get("city"), raw.get("state"), raw.get("country"))]
    return "; ".join(dict.fromkeys(p for p in places if p)) or None


class WorkableAdapter:
    kind: ClassVar[str] = "workable"
    display_name: ClassVar[str] = "Workable job boards"
    terms_note: ClassVar[str] = (
        "Public careers-widget feed; no key needed. "
        "Applications go through the employer's hosted form."
    )

    def __init__(self, http: SourceHttp) -> None:
        self.http = http

    async def search(self, query: SearchQuery) -> SourceResult:
        result = SourceResult()
        for company in query.companies:
            token = company.board_token
            try:
                data = await self.http.get_json(f"{API}/{token}", params={"details": "true"})
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 404:
                    result.invalid_boards.append(token)
                else:
                    result.errors.append(f"{token}: HTTP {exc.response.status_code}")
                continue
            except (httpx.HTTPError, ValueError) as exc:
                result.errors.append(f"{token}: {type(exc).__name__}")
                continue
            jobs = data.get("jobs") if isinstance(data, dict) else None
            if not isinstance(jobs, list):
                result.errors.append(f"{token}: unexpected response shape")
                continue
            for raw in jobs:
                job = self.normalize(raw, company)
                if job:
                    result.jobs.append(job)
            result.complete_boards.append(token)
        return result

    def normalize(self, raw: dict[str, Any], company: CompanyRef) -> NormalizedJob | None:
        code = raw.get("shortcode")
        if not code or not raw.get("title"):
            return None
        location = _location(raw)
        remote = "remote" if str(raw.get("telecommuting")).lower() == "true" else None
        html = raw.get("description") or None
        text = html_to_text(html) if html else None
        url = f"https://apply.workable.com/{company.board_token}/j/{code}/"
        employment = EMPLOYMENT.get((raw.get("employment_type") or "").lower())
        return NormalizedJob(
            source=self.kind,
            source_job_id=str(code),
            company_name=company.name,
            company_board_token=company.board_token,
            title=raw["title"].strip(),
            location=location,
            remote_type=remote or detect_remote(location, raw["title"]),
            employment_type=employment or detect_employment_type(raw["title"], text),
            description_html=html,
            description_text=text,
            canonical_url=url,
            apply_url=f"{url}apply/",
            posted_at=_date(raw.get("published_on") or raw.get("created_at")),
            ats_type="workable",
            complete_feed=True,
        )
