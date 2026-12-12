"""Greenhouse-hosted application forms (boards.greenhouse.io, job-boards.greenhouse.io).

Field discovery is label-driven, so custom questions are read from the page rather than
hard-coded. Not exercised against live Greenhouse boards: live navigation is disabled until
the user enables it, and the selectors below should be re-checked on first live use.
Many Greenhouse boards use reCAPTCHA; when present the adapter stops and asks the user.
"""

import re
from typing import ClassVar
from urllib.parse import urlparse

from app.automation.adapters.base import LabelDrivenAdapter

HOSTS = ("boards.greenhouse.io", "job-boards.greenhouse.io")


class GreenhouseAdapter(LabelDrivenAdapter):
    name: ClassVar[str] = "greenhouse"
    form_selector: ClassVar[str] = "#application-form, #application_form, form#application"
    submit_selector: ClassVar[str] = "#submit_app, button[type=submit]"
    confirmation_text: ClassVar[re.Pattern[str]] = re.compile(
        r"thank you for applying|application (has been )?(received|submitted)", re.I)

    def matches(self, url: str) -> bool:
        host = urlparse(url).hostname or ""
        return any(host == h or host.endswith("." + h) for h in HOSTS)
