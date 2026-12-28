"""ATS adapter interface and the shared, label-driven implementation.

An adapter knows one family of application sites: how to recognize them, where the form is,
how to tell a CAPTCHA or sign-in wall apart from a form, which button submits, and what a
confirmation looks like. Field discovery and filling are shared.
"""

import contextlib
import re
from typing import ClassVar, Protocol
from urllib.parse import urlparse

from playwright.async_api import Locator, Page
from pydantic import BaseModel

from app.automation.fields import EXTRACT_JS, FormField, locator_for
from app.automation.mapping import FilledField
from app.core.config import get_settings


class Blocker(BaseModel):
    kind: str  # captcha | login | closed | no_form
    detail: str


class Confirmation(BaseModel):
    confirmed: bool
    reference: str | None = None
    url: str
    message: str | None = None
    error: str | None = None
    rejected: bool = False  # the site showed its own error message: the form was not accepted


class PageState(BaseModel):
    """What the page showed just before the submit click, so a confirmation or error that
    was already there (a job description that says "thank you for your interest", a hidden
    error template) is never read as the site's answer."""

    text: str = ""
    errors: list[str] = []


class StatusCheck(BaseModel):
    """Result of asking the ATS whether an application exists. None = cannot tell."""

    submitted: bool | None
    reference: str | None = None
    detail: str


class ATSAdapter(Protocol):
    name: ClassVar[str]
    # False where the site needs an account before applying (Workday, Taleo...): agents can
    # never finish those alone, so autonomous runs do not pick them.
    unattended: ClassVar[bool]

    def matches(self, url: str) -> bool: ...
    async def verify_destination(self, page: Page, expected_url: str) -> str | None: ...
    async def detect_blocker(self, page: Page) -> Blocker | None: ...
    async def extract_fields(self, page: Page) -> list[FormField]: ...
    async def fill(self, page: Page, filled: list[FilledField]) -> list[str]: ...
    async def advance(self, page: Page) -> bool: ...
    async def submit(self, page: Page) -> None: ...
    async def submit_ready(self, page: Page) -> bool: ...
    async def detect_challenge(self, page: Page) -> Blocker | None: ...
    async def snapshot(self, page: Page) -> PageState: ...
    async def read_confirmation(self, page: Page,
                                before: PageState | None = None) -> Confirmation: ...
    async def check_status(self, job_url: str, email: str) -> StatusCheck: ...


# A CAPTCHA the person has to interact with. Score-based, invisible checks (invisible
# reCAPTCHA v2/v3/Enterprise, invisible hCaptcha, Cloudflare Turnstile in managed or
# non-interactive mode) ask nothing of the person and are not blockers: the page runs them
# itself, and if the site then wants a challenge solved, detect_challenge sees it after the
# click and the agent stops and asks the user. Agents never solve or bypass a challenge.
# Button-bound widgets (<button class="g-recaptcha" data-callback>) are invisible by design.
VISIBLE_WIDGETS = ("div.g-recaptcha:not([data-size=invisible])",
                   "div.h-captcha:not([data-size=invisible])",
                   ".cf-turnstile:not([data-appearance=interaction-only]):not([data-execution=execute])")
CHALLENGE_FRAMES = ("iframe[src*='recaptcha'][src*='/anchor']:not([src*='size=invisible'])",
                    "iframe[src*='recaptcha'][src*='/bframe']",
                    "iframe[src*='hcaptcha'][src*='frame=checkbox']",
                    "iframe[src*='hcaptcha'][src*='frame=challenge']",
                    "iframe[src*='challenges.cloudflare.com']")
CAPTCHA_DETAIL = ("The form shows a CAPTCHA. It must be completed by you; agents never solve or "
                  "bypass CAPTCHAs.")
LOGIN_HINT = re.compile(r"\b(sign in|log in|login)\b", re.I)
# The site refuses this browser ("We couldn't process your request. Please access the
# application from a different browser and try again."): some sites turn away automated
# browsers. Nothing is sent; the job goes to the user's own Chrome, where the extension
# fills it and the user submits. Agents never disguise the browser to get past this.
BROWSER_REFUSED = re.compile(
    r"\b(from|use|using|try|switch to|open (it|this) in) (a |an )?(different|another|"
    r"other|supported) browser\b(?!s)|"
    r"(unusual|suspicious|automated) (traffic|activity|requests|queries|browser)|"
    r"(bot|automation|automated access) (was )?detected|"
    r"verify (that )?you are (a )?human|are you a robot|"
    r"request (was |has been )?(blocked|denied|rejected) for security|"
    r"access (to this page )?(has been )?denied", re.I)
REFUSED_DETAIL = ("The site refused Job-Hunter's automated browser (“{quote}”), so nothing was "
                  "sent. Open the job in your own Chrome: the Job-Hunter extension fills the form "
                  "and you press Submit.")


def refusal_in(text: str) -> Blocker | None:
    """A refusal message in this page text, or None."""
    m = BROWSER_REFUSED.search(text or "")
    if not m:
        return None
    start = max(0, (text.rfind(".", 0, m.start()) + 1) if "." in text[:m.start()] else 0)
    end = text.find(".", m.end())
    quote = " ".join(text[start:(end + 1) if end != -1 else m.end() + 60].split())[:200]
    return Blocker(kind="browser_refused", detail=REFUSED_DETAIL.format(quote=quote))
MIN_WIDGET_PX = 30  # anything smaller is not something a person could click


async def _visible(page: Page, selector: str) -> bool:
    loc = page.locator(selector)
    for i in range(min(await loc.count(), 5)):
        try:
            box = await loc.nth(i).bounding_box()
        except Exception:  # noqa: BLE001 - detached or cross-origin; treat as not visible
            box = None
        if box and box["width"] >= MIN_WIDGET_PX and box["height"] >= MIN_WIDGET_PX \
                and await loc.nth(i).is_visible():
            return True
    return False


# The page's visible text, including text inside open shadow roots (web-component sites).
DEEP_TEXT_JS = r"""() => {
  const parts = [document.body ? document.body.innerText : ''];
  const walk = (root) => { for (const el of root.querySelectorAll('*')) {
    if (el.shadowRoot) { parts.push(el.shadowRoot.textContent || ''); walk(el.shadowRoot); } } };
  walk(document);
  return parts.join('\n').replace(/[ \t]+/g, ' ');
}"""


async def page_text(page: Page) -> str:
    return str(await page.evaluate(DEEP_TEXT_JS))


def mock_family_match(url: str, family: str) -> bool:
    """Development only: the mock ATS serves look-alikes of each family at /<family>-mock/...
    so adapters can be tested without touching real employers."""
    settings = get_settings()
    if settings.env == "production":
        return False  # never in production: these hosts are the server's own loopback
    parsed = urlparse(url)
    base = urlparse(settings.mock_ats_base_url).hostname
    hosts = {base, "mock-ats", "mock-ats.test", "localhost", "127.0.0.1"}
    first = parsed.path.strip("/").split("/", 1)[0]
    return parsed.hostname in hosts and first == f"{family}-mock"


def host_matches(url: str, hosts: tuple[str, ...]) -> bool:
    host = urlparse(url).hostname or ""
    return any(host == h or host.endswith("." + h) for h in hosts)


OPTION_TEXT_JS = """el => (el.closest('label')?.textContent
  || (el.id && el.getRootNode().querySelector?.(`label[for="${CSS.escape(el.id)}"]`)?.textContent)
  || el.value).replace(/\\s+/g, ' ').trim()"""


class LabelDrivenAdapter:
    """Shared behaviour; subclasses set selectors and confirmation patterns."""

    name: ClassVar[str] = "generic"
    unattended: ClassVar[bool] = True
    form_selector: ClassVar[str] = "form"
    submit_selector: ClassVar[str] = "button[type=submit], input[type=submit]"
    # Multi-step forms: the button that moves to the next page, when there is no submit yet.
    next_selector: ClassVar[str | None] = None
    confirmation_text: ClassVar[re.Pattern[str]] = re.compile(
        r"thank you for (applying|your application)|application (was )?(received|submitted)",
        re.I)
    reference_selector: ClassVar[str | None] = None
    # The POST that carries the application, when the page sends other POSTs too.
    submit_request: ClassVar[re.Pattern[str] | None] = None
    confirmation_wait_ms: ClassVar[int] = 5000  # single-page apps render it after the response
    error_selector: ClassVar[str] = ".error, [role=alert], .field-error"

    def matches(self, url: str) -> bool:  # pragma: no cover - overridden
        return False

    async def verify_destination(self, page: Page, expected_url: str) -> str | None:
        """Return a problem description, or None when the page is the expected site."""
        want = urlparse(expected_url).hostname
        got = urlparse(page.url).hostname
        # A move between the same ATS's own hosts (Greenhouse sends boards.greenhouse.io to
        # job-boards.greenhouse.io) is still the employer's official form.
        if want != got and not (self.matches(expected_url) and self.matches(page.url)):
            return f"Redirected to {got}, expected {want}"
        if not self.matches(page.url):
            return f"{got} is not a {self.name} application site"
        return None

    async def detect_refusal(self, page: Page) -> Blocker | None:
        """The site refusing this browser, on screen now."""
        try:
            text = await page.evaluate(DEEP_TEXT_JS)
        except Exception:  # noqa: BLE001 - page navigating; nothing to read yet
            return None
        return refusal_in(str(text)[:20000])

    async def detect_challenge(self, page: Page) -> Blocker | None:
        """A CAPTCHA the person must interact with, on screen now, or the site refusing this
        browser."""
        refused = await self.detect_refusal(page)
        if refused:
            return refused
        for sel in VISIBLE_WIDGETS:
            if await page.locator(sel).count():
                return Blocker(kind="captcha", detail=CAPTCHA_DETAIL)
        for sel in CHALLENGE_FRAMES:
            if await _visible(page, sel):
                return Blocker(kind="captcha", detail=CAPTCHA_DETAIL)
        return None

    async def has_form(self, page: Page) -> bool:
        return await page.locator(self.form_selector).count() > 0

    async def detect_blocker(self, page: Page) -> Blocker | None:
        challenge = await self.detect_challenge(page)
        if challenge:
            return challenge
        has_form = await self.has_form(page)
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
        known = set(FormField.model_fields["kind"].annotation.__args__)  # type: ignore[union-attr]
        for r in raw:
            if r["kind"] not in known:
                r["kind"] = "text"  # month, week, datetime-local...: typed as text
        return [FormField.model_validate(r) for r in raw]

    async def form(self, page: Page) -> Locator:
        """The form container. form_selector lists candidates in order of preference: the
        first one present wins (a plain selector list would match in page order)."""
        for sel in (part.strip() for part in self.form_selector.split(",")):
            loc = page.locator(sel)
            if await loc.count():
                return loc.first
        return page.locator("body")

    async def control(self, page: Page, key: str) -> Locator:
        return (await self.form(page)).locator(locator_for(key))

    async def fill(self, page: Page, filled: list[FilledField]) -> list[str]:
        """Fill fields; return the labels that could not be filled."""
        problems: list[str] = []
        for f in filled:
            try:
                if await self.fill_custom(page, f):
                    continue
                ctl = await self.control(page, f.name)
                if f.kind == "file":
                    await ctl.first.set_input_files(f.value)
                elif f.kind == "select":
                    await ctl.first.select_option(label=f.value)
                elif f.kind == "radio":
                    radios = ctl
                    for i in range(await radios.count()):
                        radio = radios.nth(i)
                        label = (await radio.evaluate(OPTION_TEXT_JS))
                        if label == f.value or (await radio.get_attribute("value")) == f.value:
                            await radio.check(force=True)
                            break
                    else:
                        problems.append(f.label)
                elif f.kind == "checkbox":
                    if f.value.lower() in ("yes", "true", "1"):
                        await ctl.first.check(force=True)
                else:
                    await ctl.first.fill(f.value)
            except Exception:  # noqa: BLE001 - reported to the caller, which escalates
                problems.append(f.label)
        return problems

    async def fill_custom(self, page: Page, f: FilledField) -> bool:
        """Hook for site widgets (yes/no buttons, autocompletes). True when handled."""
        return False

    async def _step_keys(self, page: Page) -> list[str]:
        return [f.name for f in await self.extract_fields(page)]

    async def advance(self, page: Page) -> bool:
        """On a multi-step form, go to the next step. True only when a different step is now
        showing: a step the site refused to leave (validation) ends the loop."""
        if not self.next_selector:
            return False
        if await self.submit_ready(page):
            return False
        nxt = page.locator(self.next_selector)
        if not await nxt.count() or not await nxt.first.is_visible():
            return False
        before = await self._step_keys(page)
        await nxt.first.click()
        for _ in range(40):  # up to ~10 s for the next step to render
            await page.wait_for_timeout(250)
            with contextlib.suppress(Exception):  # mid-navigation: try again
                after = await self._step_keys(page)
                if after and after != before:
                    return True
        return False

    async def submit_ready(self, page: Page) -> bool:
        """The submit button is on screen (the form reached its last step)."""
        button = (await self.form(page)).locator(self.submit_selector).first
        try:
            return await button.count() > 0 and await button.is_visible()
        except Exception:  # noqa: BLE001 - detached mid-render
            return False

    async def submit(self, page: Page) -> None:
        await (await self.form(page)).locator(self.submit_selector).first.click()

    async def visible_errors(self, page: Page) -> list[str]:
        """Error messages a person can see now. Hidden templates and empty live regions
        are not errors."""
        out: list[str] = []
        loc = page.locator(self.error_selector)
        with contextlib.suppress(Exception):  # mid-navigation: nothing readable yet
            for i in range(min(await loc.count(), 20)):
                el = loc.nth(i)
                if await el.is_visible():
                    text = (await el.inner_text()).strip()
                    if text:
                        out.append(text[:300])
        return out

    async def snapshot(self, page: Page) -> PageState:
        return PageState(text=await page_text(page), errors=await self.visible_errors(page))

    def _count(self, text: str) -> int:
        return sum(1 for _ in self.confirmation_text.finditer(text))

    async def read_confirmation(self, page: Page,
                                before: PageState | None = None) -> Confirmation:
        """Wait for the site's answer to the submit click. Only what is new since the click
        counts: a confirmation phrase must appear more often than before, and an error must
        be visible and not have been on screen before."""
        before = before or PageState()
        baseline = self._count(before.text)

        async def new_errors() -> list[str]:
            return [e for e in await self.visible_errors(page) if e not in before.errors]

        body = await page_text(page)
        waited = 0
        steady = 0  # polls in a row that showed the same new error
        last: list[str] = []
        while self._count(body) <= baseline and waited < self.confirmation_wait_ms:
            errors = await new_errors()
            # A transient alert ("Submitting...") is not an answer: stop early only once
            # the same error has stayed on screen for about a second.
            steady = steady + 1 if errors and errors == last else 0
            last = errors
            if steady >= 4:
                break
            await page.wait_for_timeout(250)
            waited += 250
            body = await page_text(page)
        reference = None
        if self.reference_selector and await page.locator(self.reference_selector).count():
            reference = (await page.locator(self.reference_selector).first.inner_text()).strip()
        if self._count(body) > baseline:
            return Confirmation(confirmed=True, reference=reference, url=page.url,
                                message=body[:300])
        errors = await new_errors()
        error = errors[0] if errors else None
        return Confirmation(confirmed=False, url=page.url, error=error or body[:300],
                            rejected=bool(error))

    async def check_status(self, job_url: str, email: str) -> StatusCheck:
        return StatusCheck(submitted=None, detail=f"{self.name} offers no way to look up an "
                                                  "application; check your email or the "
                                                  "employer's portal.")
