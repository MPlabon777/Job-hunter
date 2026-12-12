"""Shared setup for agent tests: a user with a verified synthetic resume and scored jobs."""

from typing import Any

import httpx

from app.api.deps import get_llm_provider
from app.llm.provider import LLMProvider
from tests.conftest import register_and_login
from tests.fixtures.resumes import SAMPLE_TEXT_RESUME


def use_llm(provider: LLMProvider) -> None:
    from app.main import app

    app.dependency_overrides[get_llm_provider] = lambda: provider


async def ready_user(client: httpx.AsyncClient, email: str = "jane@example.com",
                     search: bool = True) -> dict[str, Any]:
    auth = await register_and_login(client, email=email)
    h = auth["headers"]
    r = await client.put("/api/v1/preferences", headers=h, json={
        "target_titles": ["SDET", "QA Engineer"], "freshness_days": 7, "min_match_score": 40})
    assert r.status_code == 200, r.text
    r = await client.post("/api/v1/resumes", headers=h, files={
        "file": ("resume.txt", SAMPLE_TEXT_RESUME.encode(), "text/plain")})
    assert r.status_code == 201, r.text
    auth["resume_id"] = r.json()["id"]
    r = await client.post(f"/api/v1/resumes/{auth['resume_id']}/parse", headers=h)
    assert r.status_code == 200, r.text
    r = await client.post("/api/v1/profile/facts/verify-all", headers=h)
    assert r.status_code == 200, r.text
    if search:
        r = await client.post("/api/v1/searches", headers=h)
        assert r.status_code == 202, r.text
        jobs = (await client.get("/api/v1/jobs", headers=h)).json()
        auth["jobs"] = {j["title"]: j for j in jobs}
    return auth
