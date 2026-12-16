"""Workable-hosted application forms (apply.workable.com/<account>/j/<code>/apply).

Structure read from a live Workable form (December 2026): <form data-ui="application-form">
with named inputs (firstname, lastname, email, CA_* custom answers, QA_* questions); the
resume input has no name and data-ui="resume"; submit is button[data-ui=apply-button]. A
privacy consent checkbox is common and is ticked only from the user's saved
"privacy_consent" answer. Workable loads Cloudflare Turnstile in managed mode; a visible
challenge stops the agent.
"""

import re
from typing import ClassVar

from app.automation.adapters.base import LabelDrivenAdapter, host_matches, mock_family_match

HOSTS = ("apply.workable.com",)


class WorkableAdapter(LabelDrivenAdapter):
    name: ClassVar[str] = "workable"
    form_selector: ClassVar[str] = "form[data-ui=application-form], form"
    submit_selector: ClassVar[str] = "button[data-ui=apply-button], button[type=submit]"
    confirmation_text: ClassVar[re.Pattern[str]] = re.compile(
        r"thank(s| you) for (applying|your application)|application (has been |was )?"
        r"(submitted|received|sent)", re.I)

    def matches(self, url: str) -> bool:
        return host_matches(url, HOSTS) or mock_family_match(url, self.name)
