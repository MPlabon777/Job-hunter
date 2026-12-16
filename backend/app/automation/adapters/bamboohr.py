"""BambooHR careers forms (<company>.bamboohr.com/careers/<id>).

Not yet checked against a live BambooHR form: the selectors follow the public form's usual
structure (a single <form> with named inputs and a "Submit Application" button) and should
be confirmed on first live use. Label-driven field discovery reads questions from the page.
"""

import re
from typing import ClassVar

from app.automation.adapters.base import LabelDrivenAdapter, host_matches, mock_family_match

HOSTS = ("bamboohr.com",)


class BambooHRAdapter(LabelDrivenAdapter):
    name: ClassVar[str] = "bamboohr"
    # Never checked against a live form: the daily autopilot does not pick these jobs in
    # autonomous mode until one supervised (assisted) submission has confirmed the selectors.
    unattended: ClassVar[bool] = False
    form_selector: ClassVar[str] = "form"
    # Anchored, so an "Apply with LinkedIn" button is never taken for the submit button.
    submit_selector: ClassVar[str] = (
        "button[type=submit]:not(:text-matches(' with ', 'i')), "
        "button:text-matches('^\\\\s*submit application\\\\s*$', 'i')")
    confirmation_text: ClassVar[re.Pattern[str]] = re.compile(
        r"application (has been |was )?(submitted|received)|thank(s| you) for (applying|your "
        r"application)", re.I)

    def matches(self, url: str) -> bool:
        return (host_matches(url, HOSTS) and "/careers" in url) or mock_family_match(url,
                                                                                    self.name)
