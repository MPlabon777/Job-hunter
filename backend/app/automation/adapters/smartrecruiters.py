"""SmartRecruiters application forms (jobs.smartrecruiters.com/.../oneclick-ui/...).

Structure read from a live SmartRecruiters form (December 2026): an Angular app of web
components with open shadow roots and no <form>; inputs have ids (first-name-input,
email-input, confirm-email-input...) but no names. The posting link redirects to the
one-click form on the same host. Forms can have a second step with screening questions,
reached with a "Next" button.
"""

import re
from typing import ClassVar

from playwright.async_api import Page

from app.automation.adapters.base import LabelDrivenAdapter, host_matches, mock_family_match
from app.automation.mapping import FilledField

HOSTS = ("jobs.smartrecruiters.com", "careers.smartrecruiters.com")


class SmartRecruitersAdapter(LabelDrivenAdapter):
    name: ClassVar[str] = "smartrecruiters"
    form_selector: ClassVar[str] = "oc-oneclick-form, form"
    # Anchored: "Apply with LinkedIn/Indeed" buttons must never count as the submit button.
    submit_selector: ClassVar[str] = (
        "button[data-test=footer-submit], "
        "button:text-matches('^\\\\s*(submit|send)( application)?\\\\s*$', 'i')")
    next_selector: ClassVar[str | None] = (
        "button[data-test=footer-next], button:text-matches('^\\\\s*(next|continue)\\\\s*$', 'i')")
    confirmation_text: ClassVar[re.Pattern[str]] = re.compile(
        r"thank(s| you) for (applying|your application)|application (has been |was )?"
        r"(submitted|received|sent)|we.ve received your application", re.I)

    def matches(self, url: str) -> bool:
        return host_matches(url, HOSTS) or mock_family_match(url, self.name)

    async def verify_destination(self, page: Page, expected_url: str) -> str | None:
        # The posting page sends the browser on to the one-click form, on the same host.
        await page.wait_for_load_state("domcontentloaded")
        return await super().verify_destination(page, expected_url)

    async def has_form(self, page: Page) -> bool:
        try:
            await page.locator("input:not([type=hidden])").first.wait_for(timeout=8000)
        except Exception:  # noqa: BLE001 - nothing rendered
            return False
        return True

    async def fill_custom(self, page: Page, f: FilledField) -> bool:
        if f.name == "#confirm-email-input" or (f.kind == "email" and "confirm" in f.label.lower()):
            await (await self.control(page, f.name)).first.fill(f.value)
            return True
        return False
