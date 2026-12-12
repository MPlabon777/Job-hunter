import httpx

from tests.integration.agent_helpers import ready_user


async def test_notifications_and_summary(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    notes = (await client.get("/api/v1/notifications", headers=h)).json()
    assert notes and notes[0]["type"] == "new_matches" and notes[0]["link"] == "/jobs?sort=score"
    job = auth["jobs"]["Senior SDET"]
    app = (await client.post(f"/api/v1/jobs/{job['id']}/applications", headers=h,
                             json={"use_llm": False})).json()["application"]
    notes = (await client.get("/api/v1/notifications?unread_only=true", headers=h)).json()
    approval = next(n for n in notes if n["type"] == "approval_needed")
    assert approval["link"] == f"/applications/{app['id']}"
    assert "Northwind Payments" in approval["title"]
    # Notification text carries no resume content or contact details.
    assert "example.com" not in (approval["body"] or "") + approval["title"]

    r = (await client.post(f"/api/v1/notifications/{approval['id']}/read", headers=h)).json()
    assert r["read_at"]
    s = (await client.get("/api/v1/reports/summary", headers=h)).json()
    assert s["jobs_discovered"] == len(auth["jobs"])
    assert s["applications_by_status"] == {"pending_approval": 1}
    assert s["pending_approvals"] == 1 and s["unread_notifications"] == 1
    assert sum(s["matches_by_category"].values()) >= len(auth["jobs"])
    assert s["average_score"] is not None and s["score_histogram"]
    assert (await client.post("/api/v1/notifications/read-all", headers=h)).json() == \
        {"marked": 1}

    other = await ready_user(client, email="bob@example.com", search=False)
    assert (await client.get("/api/v1/notifications", headers=other["headers"])).json() == []
    r = await client.post(f"/api/v1/notifications/{approval['id']}/read",
                          headers=other["headers"])
    assert r.status_code == 404
