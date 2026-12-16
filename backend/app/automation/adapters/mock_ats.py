"""Adapter for the bundled mock ATS (mock_sites/ats.py)."""

import re
from typing import ClassVar
from urllib.parse import urlparse

import httpx
from playwright.async_api import Page

from app.automation.adapters.base import LabelDrivenAdapter, StatusCheck
from app.core.config import get_settings


class MockATSAdapter(LabelDrivenAdapter):
    name: ClassVar[str] = "mock"
    form_selector: ClassVar[str] = "#application-form"
    submit_selector: ClassVar[str] = "#submit_app"
    reference_selector: ClassVar[str | None] = "#confirmation-number"
    confirmation_text: ClassVar[re.Pattern[str]] = re.compile(
        r"thank you for applying|already applied", re.I)

    def matches(self, url: str) -> bool:
        settings = get_settings()
        if settings.env == "production":
            return False  # development and test only: these hosts are loopback addresses
        host = urlparse(url).hostname or ""
        base = urlparse(settings.mock_ats_base_url).hostname
        return host in {base, "mock-ats", "mock-ats.test", "localhost", "127.0.0.1"}

    async def verify_destination(self, page: Page, expected_url: str) -> str | None:
        problem = await super().verify_destination(page, expected_url)
        if problem:
            return problem
        marker = await page.locator('meta[name="ats"]').get_attribute("content")
        return None if marker == "mock-ats" else "Page is not served by the mock ATS"

    async def check_status(self, job_url: str, email: str) -> StatusCheck:
        parsed = urlparse(job_url)
        board, _, job_id = parsed.path.strip("/").partition("/jobs/")
        base = f"{parsed.scheme}://{parsed.netloc}"
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                r = await client.get(f"{base}/api/applications",
                                     params={"job": f"{board}/{job_id}", "email": email})
                r.raise_for_status()
        except httpx.HTTPError as exc:
            return StatusCheck(submitted=None, detail=f"Status lookup failed: {type(exc).__name__}")
        found = r.json()
        if found:
            return StatusCheck(submitted=True, reference=found[0]["confirmation"],
                               detail="The ATS has this application on record")
        return StatusCheck(submitted=False, detail="The ATS has no application on record")
