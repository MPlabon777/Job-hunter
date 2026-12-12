"""Lever Postings API (public, read-only, no authentication).

GET https://api.lever.co/v0/postings/{site}?mode=json lists a company's published jobs.
Applying through the API needs the employer's key, so this adapter only reads.
"""

from typing import Any, ClassVar

import httpx

from app.sources.base import CompanyRef, NormalizedJob, SearchQuery, SourceResult
from app.sources.http import SourceHttp
from app.sources.normalize import detect_employment_type, detect_remote, parse_timestamp

API = "https://api.lever.co/v0/postings"


class LeverAdapter:
    kind: ClassVar[str] = "lever"
    display_name: ClassVar[str] = "Lever job boards"
    terms_note: ClassVar[str] = (
        "Official public Postings API; reading published postings needs no key. "
        "Applications go through the employer's hosted form."
    )

    def __init__(self, http: SourceHttp) -> None:
        self.http = http

    async def search(self, query: SearchQuery) -> SourceResult:
        result = SourceResult()
        for company in query.companies:
            try:
                data = await self.http.get_json(
                    f"{API}/{company.board_token}", params={"mode": "json"}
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
            if not isinstance(data, list):
                result.errors.append(f"{company.board_token}: unexpected response shape")
                continue
            for raw in data:
                job = self.normalize(raw, company)
                if job:
                    result.jobs.append(job)
            result.complete_boards.append(company.board_token)
        return result

    def normalize(self, raw: dict[str, Any], company: CompanyRef) -> NormalizedJob | None:
        if not raw.get("id") or not raw.get("text") or not raw.get("hostedUrl"):
            return None
        categories = raw.get("categories") or {}
        location = categories.get("location") or ", ".join(categories.get("allLocations") or [])
        parts = [raw.get("descriptionPlain") or ""]
        html_parts = [raw.get("description") or ""]
        for block in raw.get("lists") or []:
            parts.append(f"\n{block.get('text', '')}\n")
            html_parts.append(
                f"<h3>{block.get('text', '')}</h3><ul>{block.get('content', '')}</ul>"
            )
            parts.append(_strip(block.get("content") or ""))
        parts.append(raw.get("additionalPlain") or "")
        text = "\n".join(p for p in parts if p).strip()
        salary = raw.get("salaryRange") or {}
        workplace = (raw.get("workplaceType") or "").lower()
        return NormalizedJob(
            source=self.kind,
            source_job_id=str(raw["id"]),
            company_name=company.name,
            company_board_token=company.board_token,
            title=raw["text"].strip(),
            location=location or None,
            remote_type={"remote": "remote", "hybrid": "hybrid", "onsite": "onsite"}.get(workplace)
            or detect_remote(location, raw["text"]),
            employment_type=detect_employment_type(categories.get("commitment"), raw["text"]),
            salary_min=salary.get("min"),
            salary_max=salary.get("max"),
            salary_currency=salary.get("currency"),
            description_html="".join(html_parts) or None,
            description_text=text or None,
            canonical_url=raw["hostedUrl"],
            apply_url=raw.get("applyUrl") or raw["hostedUrl"],
            posted_at=parse_timestamp(raw.get("createdAt")),
            ats_type="lever",
            complete_feed=True,
        )


def _strip(fragment: str) -> str:
    from app.sources.normalize import html_to_text

    return html_to_text(fragment)
