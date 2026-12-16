from app.automation.adapters.account_required import ICIMSAdapter, TaleoAdapter, WorkdayAdapter
from app.automation.adapters.ashby import AshbyAdapter
from app.automation.adapters.bamboohr import BambooHRAdapter
from app.automation.adapters.base import ATSAdapter
from app.automation.adapters.greenhouse import GreenhouseAdapter
from app.automation.adapters.jobvite import JobviteAdapter
from app.automation.adapters.lever import LeverAdapter
from app.automation.adapters.mock_ats import MockATSAdapter
from app.automation.adapters.smartrecruiters import SmartRecruitersAdapter
from app.automation.adapters.workable import WorkableAdapter

# Most specific first: the mock ATS adapter matches any development host, so the family
# look-alikes it serves (/<family>-mock/...) must be claimed by their own adapters before it.
ADAPTERS: list[ATSAdapter] = [
    GreenhouseAdapter(), LeverAdapter(), AshbyAdapter(), WorkableAdapter(),
    SmartRecruitersAdapter(), BambooHRAdapter(), JobviteAdapter(), WorkdayAdapter(),
    TaleoAdapter(), ICIMSAdapter(), MockATSAdapter(),
]


def adapter_for(url: str) -> ATSAdapter | None:
    return next((a for a in ADAPTERS if a.matches(url)), None)


def can_submit_unattended(url: str) -> bool:
    """True when an adapter could fill and submit this form without the user signing in."""
    adapter = adapter_for(url)
    return adapter is not None and adapter.unattended
