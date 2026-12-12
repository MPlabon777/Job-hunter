import httpx

from tests.conftest import register_and_login


async def test_profile_update_and_phone_encrypted_at_rest(
    client: httpx.AsyncClient, owner_conn
) -> None:  # type: ignore[no-untyped-def]
    auth = await register_and_login(client)
    r = await client.patch("/api/v1/profile", headers=auth["headers"],
                           json={"first_name": "Jane", "phone": "+1 512 555 0100",
                                 "linkedin_url": "https://linkedin.com/in/jane"})
    assert r.status_code == 200 and r.json()["phone"] == "+1 512 555 0100"
    owner_conn.execute("SELECT set_config('app.user_id', %s, false)", (auth["user_id"],))
    raw = owner_conn.execute("SELECT phone FROM user_profiles").fetchone()[0]
    assert "555" not in raw and raw.startswith("gAAAA")


async def test_profile_rejects_unknown_fields(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    r = await client.patch("/api/v1/profile", headers=auth["headers"], json={"user_id": "x"})
    assert r.status_code == 422


async def test_preferences_defaults_are_safe(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    prefs = (await client.get("/api/v1/preferences", headers=auth["headers"])).json()
    assert prefs["automation_mode"] == "research_only"
    assert prefs["automation_paused"] is False
    assert abs(sum(prefs["score_weights"].values()) - 1.0) < 1e-9


async def test_preferences_update(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    r = await client.put("/api/v1/preferences", headers=auth["headers"], json={
        "target_titles": ["SDET", "QA Automation Engineer"],
        "work_modes": ["remote", "hybrid"],
        "excluded_companies": ["Initech"],
        "min_match_score": 70,
    })
    assert r.status_code == 200
    body = r.json()
    assert body["target_titles"] == ["SDET", "QA Automation Engineer"]
    assert body["work_modes"] == ["remote", "hybrid"]
    assert body["automation_mode"] == "research_only"
    r = await client.put("/api/v1/preferences", headers=auth["headers"],
                         json={"automation_mode": "autonomous"})
    assert r.status_code == 422


async def test_autonomous_mode_requires_password(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    r = await client.put("/api/v1/automation", headers=auth["headers"],
                         json={"automation_mode": "autonomous"})
    assert r.status_code == 401
    r = await client.put("/api/v1/automation", headers=auth["headers"],
                         json={"automation_mode": "autonomous", "current_password": "wrong"})
    assert r.status_code == 401
    r = await client.put("/api/v1/automation", headers=auth["headers"],
                         json={"automation_mode": "assisted", "daily_application_limit": 3})
    assert r.status_code == 200 and r.json()["automation_mode"] == "assisted"
    r = await client.put("/api/v1/automation", headers=auth["headers"], json={
        "automation_mode": "autonomous", "current_password": "correct horse battery"})
    assert r.status_code == 200 and r.json()["automation_mode"] == "autonomous"
    assert r.json()["daily_application_limit"] == 3


async def test_pause_and_resume(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    r = await client.post("/api/v1/automation/pause", headers=auth["headers"])
    assert r.json()["automation_paused"] is True
    r = await client.post("/api/v1/automation/resume", headers=auth["headers"])
    assert r.json()["automation_paused"] is False


async def test_verified_answers_crud(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    body = {"question_key": "work_authorization_us", "question_text": "Are you authorized?",
            "answer": "Yes", "sensitive": True, "reuse_allowed": True}
    r = await client.put("/api/v1/profile/answers", headers=auth["headers"], json=body)
    assert r.status_code == 200 and r.json()["answer"] == "Yes"
    r = await client.put("/api/v1/profile/answers", headers=auth["headers"],
                         json={**body, "answer": "Yes, no sponsorship needed"})
    answers = (await client.get("/api/v1/profile/answers", headers=auth["headers"])).json()
    assert len(answers) == 1 and answers[0]["answer"] == "Yes, no sponsorship needed"
    r = await client.delete("/api/v1/profile/answers/work_authorization_us",
                            headers=auth["headers"])
    assert r.status_code == 204
