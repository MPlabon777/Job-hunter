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
