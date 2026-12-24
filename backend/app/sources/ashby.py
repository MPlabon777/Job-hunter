"""Ashby Job Postings API (public, read-only, no authentication).

GET https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true lists a
company's published jobs. This is Ashby's documented public endpoint for career pages;
applying goes through the employer's hosted form at jobs.ashbyhq.com.
"""

from decimal import Decimal
from typing import Any, ClassVar

import httpx

from app.sources.base import CompanyRef, NormalizedJob, SearchQuery, SourceResult
from app.sources.http import SourceHttp
from app.sources.normalize import detect_employment_type, detect_remote, parse_timestamp

API = "https://api.ashbyhq.com/posting-api/job-board"
EMPLOYMENT = {"fulltime": "full_time", "parttime": "part_time", "contract": "contract",
              "intern": "internship", "temporary": "temporary"}
WORKPLACE = {"remote": "remote", "hybrid": "hybrid", "onsite": "onsite"}


def _place(location: str | None, address: dict[str, Any] | None) -> str | None:
    """A location with its country added when the address names one the text leaves out
    ("New York" + United States), so country rules can read it."""
    country = (((address or {}).get("postalAddress") or {}).get("addressCountry") or "").strip()
    location = (location or "").strip()
    if country and country.lower() not in location.lower():
        return f"{location}, {country}" if location else country
    return location or None


class AshbyAdapter:
    kind: ClassVar[str] = "ashby"
    display_name: ClassVar[str] = "Ashby job boards"
    terms_note: ClassVar[str] = (
        "Official public Job Postings API for career pages; no key needed. "
        "Applications go through the employer's hosted form."
    )

    def __init__(self, http: SourceHttp) -> None:
        self.http = http

    async def search(self, query: SearchQuery) -> SourceResult:
        result = SourceResult()
        for company in query.companies:
            try:
                data = await self.http.get_json(f"{API}/{company.board_token}",
                                                params={"includeCompensation": "true"})
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 404:
                    result.invalid_boards.append(company.board_token)
                else:
                    result.errors.append(f"{company.board_token}: HTTP {exc.response.status_code}")
                continue
            except (httpx.HTTPError, ValueError) as exc:
                result.errors.append(f"{company.board_token}: {type(exc).__name__}")
                continue
            jobs = data.get("jobs") if isinstance(data, dict) else None
            if not isinstance(jobs, list):
                result.errors.append(f"{company.board_token}: unexpected response shape")
                continue
            for raw in jobs:
                job = self.normalize(raw, company)
                if job:
                    result.jobs.append(job)
            result.complete_boards.append(company.board_token)
        return result

    def normalize(self, raw: dict[str, Any], company: CompanyRef) -> NormalizedJob | None:
        if not raw.get("id") or not raw.get("title") or not raw.get("jobUrl"):
            return None
        if raw.get("isListed") is False:
            return None
        places = [_place(raw.get("location"), raw.get("address"))]
        places += [_place(s.get("location"), s.get("address"))
                   for s in raw.get("secondaryLocations") or []]
        location = "; ".join(dict.fromkeys(p for p in places if p)) or None
        workplace = (raw.get("workplaceType") or "").lower()
        remote = WORKPLACE.get(workplace) or ("remote" if raw.get("isRemote") else None)
        salary_min = salary_max = None
        currency = None
        for comp in (raw.get("compensation") or {}).get("summaryComponents") or []:
            if comp.get("compensationType") == "Salary" and comp.get("interval") == "1 YEAR":
                salary_min = Decimal(str(comp["minValue"])) if comp.get("minValue") else None
                salary_max = Decimal(str(comp["maxValue"])) if comp.get("maxValue") else None
                currency = comp.get("currencyCode")
                break
        employment = EMPLOYMENT.get((raw.get("employmentType") or "").lower())
        return NormalizedJob(
            source=self.kind,
            source_job_id=str(raw["id"]),
            company_name=company.name,
            company_board_token=company.board_token,
            title=raw["title"].strip(),
            location=location,
            remote_type=remote or detect_remote(location, raw["title"]),
            employment_type=employment or detect_employment_type(None, raw["title"]),
            salary_min=salary_min,
            salary_max=salary_max,
            salary_currency=currency,
            description_html=raw.get("descriptionHtml") or None,
            description_text=(raw.get("descriptionPlain") or "").strip() or None,
            canonical_url=raw["jobUrl"],
            apply_url=raw.get("applyUrl") or raw["jobUrl"],
            posted_at=parse_timestamp(raw.get("publishedAt")),
            ats_type="ashby",
            complete_feed=True,
        )
