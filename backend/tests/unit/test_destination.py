from types import SimpleNamespace

from app.automation.adapters.greenhouse import GreenhouseAdapter


async def test_greenhouse_host_move_is_still_the_official_form() -> None:
    adapter = GreenhouseAdapter()
    page = SimpleNamespace(url="https://job-boards.greenhouse.io/acme/jobs/123")
    assert await adapter.verify_destination(
        page, "https://boards.greenhouse.io/acme/jobs/123") is None  # type: ignore[arg-type]
    elsewhere = SimpleNamespace(url="https://evil.example.com/acme/jobs/123")
    problem = await adapter.verify_destination(
        elsewhere, "https://boards.greenhouse.io/acme/jobs/123")  # type: ignore[arg-type]
    assert problem is not None and "Redirected" in problem


def test_job_refs_from_board_urls() -> None:
    from app.services.extension import ats_job_ref

    assert ats_job_ref("https://jobs.smartrecruiters.com/BoschGroup/744000168809989-staff-"
                       "engineer?oga=true") == ("smartrecruiters", "744000168809989")
    assert ats_job_ref("https://jobs.smartrecruiters.com/BoschGroup") is None
    assert ats_job_ref("https://jobs.ashbyhq.com/acme/0b6c4f1e-2c1a-4d6f-9f7e-1a2b3c4d5e6f"
                       "/application") == ("ashby", "0b6c4f1e-2c1a-4d6f-9f7e-1a2b3c4d5e6f")


def test_workable_job_refs() -> None:
    from app.services.extension import ats_job_ref

    assert ats_job_ref("https://apply.workable.com/aretum/j/28FBA4E8D6/apply/") == (
        "workable", "28FBA4E8D6")
    assert ats_job_ref("https://apply.workable.com/j/28fba4e8d6") == ("workable", "28FBA4E8D6")
    assert ats_job_ref("https://apply.workable.com/aretum/") is None


def test_watchlist_board_names_allow_dots_but_not_dot_only() -> None:
    import pydantic
    import pytest

    from app.schemas.jobs import WatchlistCompanyIn

    ok = WatchlistCompanyIn(name="Rivian VW", ats_type="ashby", board_token="rivianvw.tech")
    assert ok.board_token == "rivianvw.tech"
    for bad in ("..", ".", "a/b"):
        with pytest.raises(pydantic.ValidationError):
            WatchlistCompanyIn(name="x", ats_type="ashby", board_token=bad)
