"""Lever-hosted application forms (jobs.lever.co/<company>/<id>/apply).

Structure read from a live Lever form (December 2026): one <form id="application-form">;
"Full name" is a single field; "Current location" is a required text box with a suggestion
list; custom questions are named cards[<uuid>][fieldN], and multi-select questions are
checkboxes sharing one name. Lever runs an invisible hCaptcha when Submit is clicked; if it
asks for a challenge, the agent stops and asks the user.
"""

import re
from typing import ClassVar

from playwright.async_api import Page

from app.automation.adapters.base import LabelDrivenAdapter, host_matches, mock_family_match
from app.automation.mapping import FilledField

HOSTS = ("jobs.lever.co", "jobs.eu.lever.co")


class LeverAdapter(LabelDrivenAdapter):
    name: ClassVar[str] = "lever"
    form_selector: ClassVar[str] = "#application-form, form.application-form"
    submit_selector: ClassVar[str] = "#btn-submit, button[type=submit]"
    confirmation_text: ClassVar[re.Pattern[str]] = re.compile(
        r"application (was )?submitted|thank you for (applying|your application)|"
        r"thanks for applying", re.I)

    def matches(self, url: str) -> bool:
        return host_matches(url, HOSTS) or mock_family_match(url, self.name)

    async def fill_custom(self, page: Page, f: FilledField) -> bool:
        if f.name != "location":
            return False
        # Type the location, then take Lever's first suggestion when it offers one.
        box = (await self.control(page, f.name)).first
        await box.fill(f.value)
        suggestion = page.locator(".dropdown-location, .location-dropdown li, "
                                  "[role=option]").first
        try:
            await suggestion.wait_for(state="visible", timeout=2500)
            await suggestion.click()
        except Exception:  # noqa: BLE001, S110 - no suggestion list: the typed value stands
            pass
        return True
