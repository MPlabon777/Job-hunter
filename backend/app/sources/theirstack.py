"""TheirStack job search API (official, keyed).

POST https://api.theirstack.com/v1/jobs/search with a Bearer key. TheirStack collects jobs
from company career sites, ATS boards and job sites, and sells search over them for uses
like this one. Docs: https://theirstack.com/en/docs/api-reference/jobs/search_jobs_v1

Every job returned costs one credit, and the same job costs again when a later call
returns it. So searches here are rationed: at most one call every
THEIRSTACK_MIN_INTERVAL_HOURS, never more than THEIRSTACK_MONTHLY_CREDITS jobs in a calendar
month, and each call asks only for jobs TheirStack discovered since the previous call. The
ration is kept in a small JSON file so it survives worker restarts.
"""

import json
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import urlsplit

import httpx

from app.sources.base import NormalizedJob, SearchQuery, SourceResult
from app.sources.http import SourceHttp
from app.sources.normalize import detect_employment_type, detect_remote, parse_timestamp

API = "https://api.theirstack.com/v1/jobs/search"
PAGE_LIMIT = 25  # the free plan's largest page
ATS_HOSTS = (("greenhouse.io", "greenhouse"), ("lever.co", "lever"), ("ashbyhq.com", "ashby"),
             ("workable.com", "workable"), ("smartrecruiters.com", "smartrecruiters"))
EMPLOYMENT = {"full_time": "full_time", "part_time": "part_time", "contract": "contract",
              "temporary": "temporary", "internship": "internship"}


def ats_for(url: str | None) -> str | None:
    host = (urlsplit(url or "").hostname or "").lower()
    for suffix, kind in ATS_HOSTS:
        if host == suffix or host.endswith("." + suffix):
            return kind
    return None


class TheirStackAdapter:
    kind: ClassVar[str] = "theirstack"
    display_name: ClassVar[str] = "TheirStack"
    terms_note: ClassVar[str] = (
        "Official API with a key; one credit per job returned (free plan: 350 a month). "
        "Searches are rationed to stay inside the monthly credit budget."
    )

    def __init__(self, http: SourceHttp, api_key: str, *, monthly_credits: int = 300,
                 min_interval_hours: float = 6.0, state_path: str = "./data/theirstack.json",
                 now: datetime | None = None) -> None:
        self.http = http
        self.api_key = api_key
        self.monthly_credits = monthly_credits
        self.min_interval = timedelta(hours=min_interval_hours)
        self.state_path = Path(state_path)
        self._now = now

    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.state_path.read_text())
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, state: dict[str, Any]) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(state))

    async def search(self, query: SearchQuery) -> SourceResult:
        result = SourceResult()
        if not self.api_key:
            result.errors.append("theirstack: THEIRSTACK_API_KEY is not set")
            return result
        now = self._now or datetime.now(UTC)
        month = now.strftime("%Y-%m")
        state = self._load()
        used = int(state.get("used", 0)) if state.get("month") == month else 0
        last = parse_timestamp(state.get("last_run"))
        if last and now - last < self.min_interval:
            return result  # not due yet: the ration allows one call per interval
        remaining = self.monthly_credits - used
        if remaining <= 0:
            return result  # this month's credits are spent
        titles = [t.replace(",", " ").strip() for t in query.titles if t.strip()]
        body: dict[str, Any] = {
            "posted_at_max_age_days": max(query.freshness_days - 1, 0),
            "job_country_code_or": ["US"],
            "limit": min(PAGE_LIMIT, remaining),
            "page": 0,
        }
        if titles:
            body["job_title_or"] = titles
        if last:  # only jobs found since the previous call, so none is paid for twice
            body["discovered_at_gte"] = last.isoformat()
        try:
            data = await self.http.post_json(
                API, body, headers={"Authorization": f"Bearer {self.api_key}"})
        except httpx.HTTPStatusError as exc:
            result.errors.append(f"theirstack: HTTP {exc.response.status_code}")
            return result
        except (httpx.HTTPError, ValueError) as exc:
            result.errors.append(f"theirstack: {type(exc).__name__}")
            return result
        jobs = data.get("data") if isinstance(data, dict) else None
        if not isinstance(jobs, list):
            result.errors.append("theirstack: unexpected response shape")
            return result
        self._save({"month": month, "used": used + len(jobs), "last_run": now.isoformat()})
        for raw in jobs:
            job = self.normalize(raw)
            if job:
                result.jobs.append(job)
        return result

    def normalize(self, raw: dict[str, Any]) -> NormalizedJob | None:
        url = raw.get("final_url") or raw.get("url") or raw.get("source_url")
        if not raw.get("id") or not raw.get("job_title") or not url:
            return None
        company = ((raw.get("company_object") or {}).get("name") or raw.get("company")
                   or "Unknown company")
        location = raw.get("location") or raw.get("short_location") or ""
        if (raw.get("country_code") or "").upper() == "US" and not re.search(
                r"united states|\busa?\b", location, re.I):
            location = f"{location}, United States" if location else "United States"
        remote = "remote" if raw.get("remote") else "hybrid" if raw.get("hybrid") else None
        statuses = raw.get("employment_statuses") or []
        employment = next((EMPLOYMENT[s] for s in statuses if s in EMPLOYMENT), None)
        text = (raw.get("description") or "").strip() or None

        def money(key: str) -> Decimal | None:
            value = raw.get(key)
            return Decimal(str(value)) if value else None

        salary_min, salary_max = money("min_annual_salary_usd"), money("max_annual_salary_usd")
        return NormalizedJob(
            source=self.kind,
            source_job_id=str(raw["id"]),
            company_name=company,
            title=raw["job_title"].strip(),
            location=location or None,
            remote_type=remote or detect_remote(location, raw["job_title"]),
            employment_type=employment or detect_employment_type(raw["job_title"], text),
            salary_min=salary_min,
            salary_max=salary_max,
            salary_currency="USD" if salary_min or salary_max else None,
            description_text=text,
            canonical_url=url,
            apply_url=url,
            posted_at=parse_timestamp(raw.get("date_posted")),
            ats_type=ats_for(url),
            complete_feed=False,
        )
