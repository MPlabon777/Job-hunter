"""SmartRecruiters Posting API (public, read-only, no authentication).

GET https://api.smartrecruiters.com/v1/companies/{company}/postings lists a company's
published jobs, newest first; /postings/{id} adds the job ad text. This is the documented
public API behind SmartRecruiters career pages. Applying goes through the employer's
hosted form at jobs.smartrecruiters.com.

Large employers publish thousands of postings, so a search reads pages only back to the
freshness window (at least 30 days) and fetches the full ad only for titles the user
searches for. Because it stops early, it never reports a board as completely read, so
jobs are not closed for being absent from it.
"""

from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

import httpx

from app.sources.base import CompanyRef, NormalizedJob, SearchQuery, SourceResult
from app.sources.http import SourceHttp
from app.sources.normalize import (
    detect_employment_type,
    detect_remote,
    html_to_text,
    parse_timestamp,
    title_matches,
)

API = "https://api.smartrecruiters.com/v1/companies"
PAGE = 100
MAX_PAGES = 20  # 2,000 newest postings per company and run
MAX_DETAILS = 40  # full job ads fetched per company and run
EMPLOYMENT = {"permanent": "full_time", "full-time": "full_time", "part-time": "part_time",
              "contract": "contract", "temporary": "temporary", "intern": "internship"}
SECTIONS = ("jobDescription", "qualifications", "additionalInformation")


class SmartRecruitersAdapter:
    kind: ClassVar[str] = "smartrecruiters"
    display_name: ClassVar[str] = "SmartRecruiters job boards"
    terms_note: ClassVar[str] = (
        "Official public Posting API for career pages; no key needed. "
        "Applications go through the employer's hosted form."
    )

    def __init__(self, http: SourceHttp) -> None:
        self.http = http

    async def search(self, query: SearchQuery) -> SourceResult:
        result = SourceResult()
        since = datetime.now(UTC) - timedelta(days=max(query.freshness_days, 30))
        for company in query.companies:
            token = company.board_token
            try:
                listed = await self._list(token, since)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 404:
                    result.invalid_boards.append(token)
                else:
                    result.errors.append(f"{token}: HTTP {exc.response.status_code}")
                continue
            except (httpx.HTTPError, ValueError) as exc:
                result.errors.append(f"{token}: {type(exc).__name__}")
                continue
            wanted = [p for p in listed if title_matches(p.get("name") or "", query.titles)]
            for summary in wanted[:MAX_DETAILS]:
                try:
                    detail = await self.http.get_json(f"{API}/{token}/postings/{summary['id']}")
                except (httpx.HTTPError, ValueError) as exc:
                    result.errors.append(f"{token}/{summary.get('id')}: {type(exc).__name__}")
                    continue
                job = self.normalize(detail if isinstance(detail, dict) else summary, company)
                if job:
                    result.jobs.append(job)
        return result

    async def _list(self, token: str, since: datetime) -> list[dict[str, Any]]:
        """Postings released since `since`. An unknown company answers 200 with none."""
        out: list[dict[str, Any]] = []
        for page in range(MAX_PAGES):
            data = await self.http.get_json(f"{API}/{token}/postings",
                                            params={"limit": PAGE, "offset": page * PAGE})
            if not isinstance(data, dict) or not isinstance(data.get("content"), list):
                raise ValueError("unexpected response shape")
            content = data["content"]
            for posting in content:
                released = parse_timestamp(posting.get("releasedDate"))
                if released is not None and released < since:
                    return out
                out.append(posting)
            if len(content) < PAGE:
                break
        return out

    def normalize(self, raw: dict[str, Any], company: CompanyRef) -> NormalizedJob | None:
        if not raw.get("id") or not raw.get("name"):
            return None
        if raw.get("active") is False:
            return None
        loc = raw.get("location") or {}
        location = loc.get("fullLocation") or ", ".join(
            p for p in (loc.get("city"), loc.get("region"), (loc.get("country") or "").upper())
            if p) or None
        remote = "remote" if loc.get("remote") else "hybrid" if loc.get("hybrid") else None
        sections = ((raw.get("jobAd") or {}).get("sections") or {})
        html = "".join(
            f"<h3>{sections[k].get('title', '')}</h3>{sections[k].get('text', '')}"
            for k in SECTIONS if isinstance(sections.get(k), dict))
        text = html_to_text(html) if html else None
        employment = EMPLOYMENT.get(((raw.get("typeOfEmployment") or {}).get("id") or "").lower())
        url = raw.get("postingUrl") or (
            f"https://jobs.smartrecruiters.com/{company.board_token}/{raw['id']}")
        return NormalizedJob(
            source=self.kind,
            source_job_id=str(raw["id"]),
            company_name=company.name,
            company_board_token=company.board_token,
            title=raw["name"].strip(),
            location=location,
            remote_type=remote or detect_remote(location, raw["name"]),
            employment_type=employment or detect_employment_type(raw["name"], text),
            description_html=html or None,
            description_text=text or None,
            canonical_url=url,
            apply_url=raw.get("applyUrl") or url,
            posted_at=parse_timestamp(raw.get("releasedDate")),
            ats_type="smartrecruiters",
            complete_feed=False,
        )
