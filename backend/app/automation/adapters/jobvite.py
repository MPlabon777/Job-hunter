"""Jobvite application forms (jobs.jobvite.com/<company>/job/<id>/apply).

Not yet checked against a live Jobvite form: the selectors follow the public form's usual
structure (a <form> with named inputs, sometimes over several pages with a "Next" button)
and should be confirmed on first live use.
"""

import re
from typing import ClassVar

from app.automation.adapters.base import LabelDrivenAdapter, host_matches, mock_family_match

HOSTS = ("jobs.jobvite.com", "app.jobvite.com")


class JobviteAdapter(LabelDrivenAdapter):
    name: ClassVar[str] = "jobvite"
    form_selector: ClassVar[str] = "form"
    submit_selector: ClassVar[str] = (
        "button[type=submit]:text-matches('send|submit|apply', 'i'), input[type=submit]")
    next_selector: ClassVar[str | None] = (
        "button:text-matches('^\\\\s*(next|continue)\\\\s*$', 'i')")
    confirmation_text: ClassVar[re.Pattern[str]] = re.compile(
        r"thank(s| you) for (applying|your application|your interest)|application (has been |"
        r"was )?(submitted|received|sent)", re.I)

    def matches(self, url: str) -> bool:
        return host_matches(url, HOSTS) or mock_family_match(url, self.name)
