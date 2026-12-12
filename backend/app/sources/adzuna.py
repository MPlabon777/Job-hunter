"""Adzuna job search API (official, keyed).

Docs: https://developer.adzuna.com/  Terms: personal job search is a permitted use; listings
shown to users must carry Adzuna attribution. Descriptions are snippets, so when an Adzuna
result points at a Greenhouse or Lever posting the full record comes from that official feed.
"""

import re
from typing import Any, ClassVar

import httpx

from app.sources.base import NormalizedJob, SearchQuery, SourceResult
from app.sources.http import SourceHttp
from app.sources.normalize import detect_employment_type, detect_remote, parse_timestamp

API = "https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"
GREENHOUSE_URL = re.compile(r"(?:boards|job-boards)\.greenhouse\.io/([\w-]+)/jobs/(\d+)")
LEVER_URL = re.compile(r"jobs\.lever\.co/([\w-]+)/([\w-]+)")


class AdzunaAdapter:
    kind: ClassVar[str] = "adzuna"
    display_name: ClassVar[str] = "Adzuna"
    terms_note: ClassVar[str] = (
        "Official API with an app ID and key. Free tier is for evaluation and personal job "
        "search; commercial use needs a licence. Show Adzuna attribution on its listings."
    )

    def __init__(self, http: SourceHttp, app_id: str, app_key: str, country: str = "us") -> None:
        self.http = http
        self.app_id = app_id
        self.app_key = app_key
        self.country = country

    async def search(self, query: SearchQuery) -> SourceResult:
        result = SourceResult()
        if not self.app_id or not self.app_key:
            result.errors.append("adzuna: ADZUNA_APP_ID and ADZUNA_APP_KEY are not set")
            return result
        locations = query.locations or [""]
        for title in query.titles or [""]:
            for where in locations:
                params: dict[str, Any] = {
                    "app_id": self.app_id,
                    "app_key": self.app_key,
                    "results_per_page": 50,
                    "what_phrase": title,
                    "max_days_old": query.freshness_days,
                    "sort_by": "date",
                    "content-type": "application/json",
                }
                if where and where.lower() != "remote":
                    params["where"] = where
                try:
                    data = await self.http.get_json(
                        API.format(country=self.country, page=1), params=params
                    )
                except httpx.HTTPError as exc:
                    result.errors.append(f"adzuna '{title}' '{where}': {type(exc).__name__}")
                    continue
                for raw in data.get("results", []):
                    job = self.normalize(raw)
                    if job:
                        result.jobs.append(job)
                if len(result.jobs) >= query.max_results:
                    return result
        return result

    def normalize(self, raw: dict[str, Any]) -> NormalizedJob | None:
        if not raw.get("id") or not raw.get("title") or not raw.get("redirect_url"):
            return None
        company = (raw.get("company") or {}).get("display_name") or "Unknown company"
        location = (raw.get("location") or {}).get("display_name")
        description = raw.get("description") or ""
        ats_type = None
        if GREENHOUSE_URL.search(description) or GREENHOUSE_URL.search(raw["redirect_url"]):
            ats_type = "greenhouse"
        contract = " ".join(filter(None, [raw.get("contract_time"), raw.get("contract_type")]))
        return NormalizedJob(
            source=self.kind,
            source_job_id=str(raw["id"]),
            company_name=company,
            title=_clean(raw["title"]),
            location=location,
            remote_type=detect_remote(raw["title"], description, location),
            employment_type=detect_employment_type(contract.replace("_", " "), raw["title"]),
            salary_min=raw.get("salary_min") if raw.get("salary_is_predicted") == "0" else None,
            salary_max=raw.get("salary_max") if raw.get("salary_is_predicted") == "0" else None,
            salary_currency="USD" if raw.get("salary_is_predicted") == "0" else None,
            description_text=_clean(description) or None,
            canonical_url=raw["redirect_url"],
            apply_url=None,  # resolved later from the employer's own posting
            posted_at=parse_timestamp(raw.get("created")),
            ats_type=ats_type,
            complete_feed=False,
        )


def _clean(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text).strip()
