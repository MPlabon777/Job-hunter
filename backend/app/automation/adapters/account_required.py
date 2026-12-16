"""Application systems that need a candidate account before anyone can apply: Workday,
Oracle Taleo / Oracle Recruiting Cloud, and iCIMS (most employers).

Agents never create accounts or sign in, so these adapters only recognize the site and stop
with a clear request for the user: sign in or create the account yourself and finish the
application, or apply with the browser extension, which fills the form in your own browser.
They are marked unattended = False, so autonomous runs skip their jobs.

iCIMS employers sometimes allow guest applications. When an iCIMS page shows an application
form with no sign-in, the adapter fills it like any label-driven form.
"""

import re
from typing import ClassVar

from playwright.async_api import Page

from app.automation.adapters.base import (
    Blocker,
    LabelDrivenAdapter,
    host_matches,
    mock_family_match,
)

ACCOUNT_HINT = re.compile(r"\b(sign in|log in|create (an )?account|candidate (home|profile)|"
                          r"forgot (your )?password)\b", re.I)


def _account_blocker(system: str) -> Blocker:
    return Blocker(kind="login", detail=f"{system} needs a candidate account to apply. Agents "
                                        "never create accounts or sign in for you: sign in "
                                        "yourself and finish this application, or open it in "
                                        "your browser and use the Job-Hunter extension to fill "
                                        "it.")


class _AccountRequired(LabelDrivenAdapter):
    unattended: ClassVar[bool] = False
    system: ClassVar[str] = "This site"
    hosts: ClassVar[tuple[str, ...]] = ()
    guest_forms: ClassVar[bool] = False

    def matches(self, url: str) -> bool:
        return host_matches(url, self.hosts) or mock_family_match(url, self.name)

    async def detect_blocker(self, page: Page) -> Blocker | None:
        challenge = await self.detect_challenge(page)
        if challenge:
            return challenge
        if not self.guest_forms:
            return _account_blocker(self.system)
        body = await page.inner_text("body")
        if await page.locator("input[type=password]").count() or (
                ACCOUNT_HINT.search(body[:3000]) and not await self.has_form(page)):
            return _account_blocker(self.system)
        return await super().detect_blocker(page)


class WorkdayAdapter(_AccountRequired):
    name: ClassVar[str] = "workday"
    system: ClassVar[str] = "Workday"
    hosts: ClassVar[tuple[str, ...]] = ("myworkdayjobs.com", "myworkday.com",
                                        "myworkdaysite.com")


class TaleoAdapter(_AccountRequired):
    name: ClassVar[str] = "taleo"
    system: ClassVar[str] = "Oracle Taleo"
    hosts: ClassVar[tuple[str, ...]] = ("taleo.net",)

    def matches(self, url: str) -> bool:
        return super().matches(url) or (host_matches(url, ("oraclecloud.com",))
                                        and "CandidateExperience" in url)


class ICIMSAdapter(_AccountRequired):
    name: ClassVar[str] = "icims"
    system: ClassVar[str] = "iCIMS"
    hosts: ClassVar[tuple[str, ...]] = ("icims.com",)
    guest_forms: ClassVar[bool] = True
    # Only the page's own application form: iCIMS often embeds the form in an iframe, and
    # an outer search form must never be mistaken for it (no form here: the user applies).
    form_selector: ClassVar[str] = "form#icims_form"
