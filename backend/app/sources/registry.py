"""Builds the configured source adapters. The only place that knows every adapter class."""

from app.core.config import Settings, get_settings
from app.sources.adzuna import AdzunaAdapter
from app.sources.ashby import AshbyAdapter
from app.sources.base import JobSourceAdapter
from app.sources.greenhouse import GreenhouseAdapter
from app.sources.http import SourceHttp
from app.sources.lever import LeverAdapter
from app.sources.mock import MockAdapter
from app.sources.smartrecruiters import SmartRecruitersAdapter
from app.sources.theirstack import TheirStackAdapter
from app.sources.workable import WorkableAdapter


def build_adapters(
    settings: Settings | None = None, http: SourceHttp | None = None
) -> dict[str, JobSourceAdapter]:
    settings = settings or get_settings()
    http = http or SourceHttp(per_minute=30)
    available: dict[str, JobSourceAdapter] = {
        "greenhouse": GreenhouseAdapter(http),
        "lever": LeverAdapter(http),
        "ashby": AshbyAdapter(http),
        "smartrecruiters": SmartRecruitersAdapter(http),
        "workable": WorkableAdapter(http),
        "adzuna": AdzunaAdapter(
            http,
            settings.adzuna_app_id,
            settings.adzuna_app_key.get_secret_value(),
            settings.adzuna_country,
        ),
        "theirstack": TheirStackAdapter(
            http,
            settings.theirstack_api_key.get_secret_value(),
            monthly_credits=settings.theirstack_monthly_credits,
            min_interval_hours=settings.theirstack_min_interval_hours,
            state_path=settings.theirstack_state_path,
        ),
        "mock": MockAdapter(settings.mock_ats_base_url),
    }
    return {kind: available[kind] for kind in settings.enabled_sources if kind in available}
