import pytest

from app.agents.orchestrator.pick_rules import in_united_states, title_excluded
from app.sources.base import NormalizedJob


@pytest.mark.parametrize("loc", [
    "Remote (US)", "Remote - US", "US-Remote", "United States", "Austin, TX",
    "San Francisco, CA", "New York, New York, United States", "Bay Area or Remote (US)",
    "Remote, USA", "Seattle, WA; London, UK", "Washington, DC", "Atlanta, GA",
    "Hawthorne, California", "Remote in the U.S.",
])
def test_us_locations_pass(loc: str) -> None:
    assert in_united_states(loc)


@pytest.mark.parametrize("loc", [
    None, "", "Remote", "Bangalore, India", "Bangalore, IN", "Bengaluru, Karnataka",
    "Toronto, ON, CA", "London, UK", "Remote - Canada", "Georgia", "Sydney, New South Wales",
    "Remote (EMEA)", "Dhaka, Bangladesh", "Hybrid",
])
def test_other_locations_fail(loc: str | None) -> None:
    assert not in_united_states(loc)


def test_title_exclusion() -> None:
    words = ["hardware", " Electrical ", ""]
    assert title_excluded("Hardware Test Engineer (Starlink)", words)
    assert title_excluded("Electrical Test Engineer", words)
    assert not title_excluded("QA Automation Engineer", words)
    assert not title_excluded("QA Automation Engineer", [])


def test_long_title_and_location_fit_their_columns() -> None:
    job = NormalizedJob(source="greenhouse", source_job_id="1", company_name="Databricks",
                        title="T" * 400, location="; ".join(["San Francisco, CA"] * 30),
                        canonical_url="https://example.com/1")
    assert len(job.title) == 300 and job.title.endswith("...")
    assert job.location is not None and len(job.location) == 300
