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
    form_selector: ClassVar[str] = "form"
    submit_selector: ClassVar[str] = ("button[type=submit], "
                                      "button:text-matches('submit application', 'i')")
    confirmation_text: ClassVar[re.Pattern[str]] = re.compile(
        r"application (has been |was )?(submitted|received)|thank(s| you) for (applying|your "
        r"(application|interest))", re.I)

    def matches(self, url: str) -> bool:
        return (host_matches(url, HOSTS) and "/careers" in url) or mock_family_match(url,
                                                                                    self.name)
