from app.automation.adapters.base import ATSAdapter
from app.automation.adapters.greenhouse import GreenhouseAdapter
from app.automation.adapters.mock_ats import MockATSAdapter

ADAPTERS: list[ATSAdapter] = [MockATSAdapter(), GreenhouseAdapter()]


def adapter_for(url: str) -> ATSAdapter | None:
    return next((a for a in ADAPTERS if a.matches(url)), None)
