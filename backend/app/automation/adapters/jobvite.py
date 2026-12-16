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
    # Never checked against a live form: the daily autopilot does not pick these jobs in
    # autonomous mode until one supervised (assisted) submission has confirmed the selectors.
    unattended: ClassVar[bool] = False
    form_selector: ClassVar[str] = "form"
    # Anchored, so "Apply with LinkedIn" or "Apply with Indeed" is never clicked as submit.
    submit_selector: ClassVar[str] = (
        "button[type=submit]:text-matches("
        "'^\\\\s*(send|submit)( (my )?application)?\\\\s*$', 'i'), "
        "input[type=submit]:not([value*=' with '])")
    next_selector: ClassVar[str | None] = (
        "button:text-matches('^\\\\s*(next|continue)\\\\s*$', 'i')")
    confirmation_text: ClassVar[re.Pattern[str]] = re.compile(
        r"thank(s| you) for (applying|your application)|application (has been |"
        r"was )?(submitted|received|sent)", re.I)

    def matches(self, url: str) -> bool:
        return host_matches(url, HOSTS) or mock_family_match(url, self.name)
