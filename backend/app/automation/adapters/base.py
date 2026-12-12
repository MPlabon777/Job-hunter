"""ATS adapter interface and the shared, label-driven implementation.

An adapter knows one family of application sites: how to recognize them, where the form is,
how to tell a CAPTCHA or sign-in wall apart from a form, which button submits, and what a
confirmation looks like. Field discovery and filling are shared.
"""

import re
from typing import ClassVar, Protocol
from urllib.parse import urlparse

from playwright.async_api import Page
from pydantic import BaseModel

from app.automation.fields import EXTRACT_JS, FormField
from app.automation.mapping import FilledField


class Blocker(BaseModel):
    kind: str  # captcha | login | closed | no_form
    detail: str


class Confirmation(BaseModel):
    confirmed: bool
    reference: str | None = None
    url: str
    message: str | None = None
    error: str | None = None


class StatusCheck(BaseModel):
    """Result of asking the ATS whether an application exists. None = cannot tell."""

    submitted: bool | None
    reference: str | None = None
    detail: str


class ATSAdapter(Protocol):
    name: ClassVar[str]

    def matches(self, url: str) -> bool: ...
    async def verify_destination(self, page: Page, expected_url: str) -> str | None: ...
    async def detect_blocker(self, page: Page) -> Blocker | None: ...
    async def extract_fields(self, page: Page) -> list[FormField]: ...
    async def fill(self, page: Page, filled: list[FilledField]) -> list[str]: ...
    async def submit(self, page: Page) -> None: ...
    async def read_confirmation(self, page: Page) -> Confirmation: ...
    async def check_status(self, job_url: str, email: str) -> StatusCheck: ...


CAPTCHA_SELECTORS = ("iframe[src*='recaptcha']", ".g-recaptcha", "iframe[src*='hcaptcha']",
                     ".h-captcha", "iframe[src*='turnstile']", ".cf-turnstile",
                     "[name='g-recaptcha-response']")
LOGIN_HINT = re.compile(r"\b(sign in|log in|login)\b", re.I)


class LabelDrivenAdapter:
    """Shared behaviour; subclasses set selectors and confirmation patterns."""

    name: ClassVar[str] = "generic"
    form_selector: ClassVar[str] = "form"
    submit_selector: ClassVar[str] = "button[type=submit], input[type=submit]"
    confirmation_text: ClassVar[re.Pattern[str]] = re.compile(
        r"thank you for (applying|your application)|application (was )?(received|submitted)",
        re.I)
    reference_selector: ClassVar[str | None] = None
    error_selector: ClassVar[str] = ".error, [role=alert], .field-error"

    def matches(self, url: str) -> bool:  # pragma: no cover - overridden
        return False

    async def verify_destination(self, page: Page, expected_url: str) -> str | None:
        """Return a problem description, or None when the page is the expected site."""
        want = urlparse(expected_url).hostname
        got = urlparse(page.url).hostname
        if want != got:
            return f"Redirected to {got}, expected {want}"
        if not self.matches(page.url):
            return f"{got} is not a {self.name} application site"
        return None

    async def detect_blocker(self, page: Page) -> Blocker | None:
        for sel in CAPTCHA_SELECTORS:
            if await page.locator(sel).count():
                return Blocker(kind="captcha", detail="The form uses a CAPTCHA. It must be "
                                                      "completed by you; agents never solve or "
                                                      "bypass CAPTCHAs.")
        has_form = await page.locator(self.form_selector).count() > 0
        if await page.locator("input[type=password]").count() and (
                not has_form or LOGIN_HINT.search(await page.title() or "")):
            return Blocker(kind="login", detail="The site requires signing in. Agents never "
                                                "sign in for you.")
        if not has_form:
            body = (await page.inner_text("body"))[:300]
            if re.search(r"no longer (accepting|available)|position (is )?(closed|filled)", body,
                         re.I):
                return Blocker(kind="closed", detail="The posting is closed.")
            return Blocker(kind="no_form", detail="No application form found on the page.")
        return None

    async def extract_fields(self, page: Page) -> list[FormField]:
        raw = await page.evaluate(EXTRACT_JS, self.form_selector)
        return [FormField.model_validate(r) for r in raw]

    async def fill(self, page: Page, filled: list[FilledField]) -> list[str]:
        """Fill fields; return the labels that could not be filled."""
        problems: list[str] = []
        form = page.locator(self.form_selector).first
        for f in filled:
            sel = f'[name="{f.name}"]'
            try:
                if f.kind == "file":
                    await form.locator(sel).set_input_files(f.value)
                elif f.kind == "select":
                    await form.locator(sel).select_option(label=f.value)
                elif f.kind == "radio":
                    radios = form.locator(sel)
                    for i in range(await radios.count()):
                        radio = radios.nth(i)
                        label = (await radio.evaluate(
                            "el => (el.closest('label')?.textContent || el.value).trim()"))
                        if label == f.value or (await radio.get_attribute("value")) == f.value:
                            await radio.check()
                            break
                    else:
                        problems.append(f.label)
                elif f.kind == "checkbox":
                    if f.value.lower() in ("yes", "true", "1"):
                        await form.locator(sel).check()
                else:
                    await form.locator(sel).fill(f.value)
            except Exception:  # noqa: BLE001 - reported to the caller, which escalates
                problems.append(f.label)
        return problems

    async def submit(self, page: Page) -> None:
        await page.locator(self.form_selector).first.locator(self.submit_selector).first.click()

    async def read_confirmation(self, page: Page) -> Confirmation:
        body = await page.inner_text("body")
        reference = None
        if self.reference_selector and await page.locator(self.reference_selector).count():
            reference = (await page.locator(self.reference_selector).first.inner_text()).strip()
        if self.confirmation_text.search(body):
            return Confirmation(confirmed=True, reference=reference, url=page.url,
                                message=body[:300])
        error = None
        if await page.locator(self.error_selector).count():
            error = (await page.locator(self.error_selector).first.inner_text()).strip()[:300]
        return Confirmation(confirmed=False, url=page.url, error=error or body[:300])

    async def check_status(self, job_url: str, email: str) -> StatusCheck:
        return StatusCheck(submitted=None, detail=f"{self.name} offers no way to look up an "
                                                  "application; check your email or the "
                                                  "employer's portal.")
