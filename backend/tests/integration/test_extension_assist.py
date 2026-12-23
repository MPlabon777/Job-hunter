"""The extension panel's extras: the match card, skills and answers confirmed in the panel,
drafts for open questions, and filling before the documents are ready."""

from typing import Any

import httpx

from tests.integration.agent_helpers import ready_user
from tests.integration.test_extension import FIELDS, PAGE, _profile, _resolve

# Asks for Playwright and Python (in the sample resume), Kubernetes (scored, not in it) and
# Kafka (a keyword outside the scoring taxonomy, not in it).
KAFKA_JOB = ("We need a Senior SDET who automates tests with Playwright and Python and has "
             "tested Kafka event streams and Kubernetes deployments across our services.")


async def _setup(client: httpx.AsyncClient, email: str = "jane@example.com",
                 **page: Any) -> tuple[dict[str, str], str]:
    auth = await ready_user(client, email=email, search=False)
    h = auth["headers"]
    await _profile(client, h)
    r = await _resolve(client, h, **page)
    assert r.status_code == 200, r.text
    return h, r.json()["job_id"]


async def _match(client: httpx.AsyncClient, h: dict[str, str], job_id: str,
                 **body: Any) -> dict[str, Any]:
    r = await client.post(f"/api/v1/extension/jobs/{job_id}/match", headers=h, json=body)
    assert r.status_code == 200, r.text
    return r.json()


async def _plan(client: httpx.AsyncClient, h: dict[str, str], job_id: str | None,
                fields: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    r = await client.post("/api/v1/extension/fill-plan", headers=h, json={
        "job_id": job_id, "page_url": PAGE, "fields": fields, **extra})
    assert r.status_code == 200, r.text
    return r.json()


async def test_match_card_agrees_with_dashboard_and_updates_with_a_confirmed_skill(
        client: httpx.AsyncClient) -> None:
    h, job_id = await _setup(client, description_text=KAFKA_JOB)
    m = await _match(client, h, job_id)
    assert any(s.startswith("Playwright") for s in m["matched"])
    assert {"Kubernetes", "Kafka"} <= set(m["missing"])
    assert m["saved"] is False
    job = (await client.get(f"/api/v1/jobs/{job_id}", headers=h)).json()
    assert job["match_score"] == m["score"]

    for skill in ("Kubernetes", "Kafka"):
        r = await client.post(f"/api/v1/extension/jobs/{job_id}/skills", headers=h,
                              json={"skill": skill})
        assert r.status_code == 200, r.text
        assert skill not in r.json()["missing"]
    assert r.json()["missing"] == [] and r.json()["score"] > m["score"]
    # It is a verified fact now, so a new resume may name it.
    facts = (await client.get("/api/v1/profile/facts?kind=skill", headers=h)).json()
    assert any(f["payload"]["items"] == ["Kafka"] and f["status"] == "verified" for f in facts
               if "items" in f["payload"])
    # Twice is the same as once, and only skills the job asks for can be added.
    await client.post(f"/api/v1/extension/jobs/{job_id}/skills", headers=h,
                      json={"skill": "Kafka"})
    again = (await client.get("/api/v1/profile/facts?kind=skill", headers=h)).json()
    assert len(again) == len(facts)
    r = await client.post(f"/api/v1/extension/jobs/{job_id}/skills", headers=h,
                          json={"skill": "Rocket Science"})
    assert r.status_code == 422


async def test_save_job_shortlists_it(client: httpx.AsyncClient) -> None:
    h, job_id = await _setup(client)
    r = await client.post(f"/api/v1/extension/jobs/{job_id}/save", headers=h)
    assert r.status_code == 204, r.text
    assert (await _match(client, h, job_id))["saved"] is True
    jobs = (await client.get("/api/v1/jobs?state=shortlisted", headers=h)).json()
    assert [j["id"] for j in jobs] == [job_id]


async def test_paused_automation_stops_automatic_match(client: httpx.AsyncClient) -> None:
    h, job_id = await _setup(client)
    r = await client.post("/api/v1/automation/pause", headers=h)
    assert r.status_code == 200, r.text
    r = await client.post(f"/api/v1/extension/jobs/{job_id}/match", headers=h,
                          json={"trigger": "auto"})
    assert r.status_code == 409
    await _match(client, h, job_id)


async def test_plan_before_documents_fills_the_rest(client: httpx.AsyncClient) -> None:
    h, job_id = await _setup(client)
    early = await _plan(client, h, job_id, FIELDS, documents_pending=True)
    assert set(early["waiting"]) == {"resume", "cover_letter"}
    assert early["files"] == [] and early["complete"] is False
    assert "first_name" in {v["name"] for v in early["values"]}
    assert not {"resume", "cover_letter"} & {e["name"] for e in early["escalations"]}

    await client.post(f"/api/v1/extension/jobs/{job_id}/materials", headers=h,
                      json={"use_llm": False})
    late = await _plan(client, h, job_id, [f for f in FIELDS if f["name"] in early["waiting"]])
    assert {f["name"] for f in late["files"]} == {"resume", "cover_letter"}
    assert late["waiting"] == []


async def test_panel_answer_is_used_on_every_later_form(client: httpx.AsyncClient) -> None:
    h, job_id = await _setup(client)
    kafka = {"name": "k", "label": "How many years have you used Kafka at Acme or elsewhere?",
             "kind": "text", "required": True}
    sponsor = next(f for f in FIELDS if f["name"] == "q_sponsorship")
    r = await client.post("/api/v1/extension/answers", headers=h, json={
        "job_id": job_id, "answers": [
            {"question": sponsor["label"], "kind": "radio", "options": ["Yes", "No"],
             "answer": "No"},
            {"question": kafka["label"], "kind": "text", "answer": "2"}]})
    assert r.status_code == 200, r.text
    saved = r.json()
    assert saved[0]["key"] == "requires_sponsorship" and saved[0]["covers"]
    assert saved[1]["covers"] is None

    # Another employer, other wording and options.
    other = (await _resolve(client, h, page_url="https://jobs.example.test/globex/9",
                            company="Globex")).json()["job_id"]
    plan = await _plan(client, h, other, [
        {"name": "s", "label": "Do you require visa sponsorship?", "kind": "select",
         "required": True, "options": ["Yes, I do", "No, I do not"]},
        {**kafka, "label": kafka["label"].replace("Acme", "Globex")}])
    assert {v["name"]: v["value"] for v in plan["values"]} == {"s": "No, I do not", "k": "2"}


async def test_a_turned_around_question_never_answers_the_usual_one(
        client: httpx.AsyncClient) -> None:
    h, job_id = await _setup(client)
    r = await client.post("/api/v1/extension/answers", headers=h, json={"answers": [
        {"question": "Can you work in the US without visa sponsorship?", "kind": "radio",
         "options": ["Yes", "No"], "answer": "Yes"}]})
    assert r.status_code == 200, r.text
    assert r.json()[0]["covers"] is None
    plan = await _plan(client, h, job_id, [
        {"name": "s", "label": "To work in the US, would you need visa sponsorship?",
         "kind": "radio", "required": True, "options": ["Yes", "No"]}])
    assert plan["values"] == []
    assert [e["name"] for e in plan["escalations"]] == ["s"]


async def test_authorized_without_sponsorship_is_remembered_from_the_panel(
        client: httpx.AsyncClient) -> None:
    h, job_id = await _setup(client)
    label = "Are you authorized to work in the United States without sponsorship?"
    field = {"name": "a", "label": label, "kind": "radio", "required": True,
             "options": ["Yes", "No"]}
    assert (await _plan(client, h, job_id, [field]))["values"] == []
    r = await client.post("/api/v1/extension/answers", headers=h, json={"answers": [
        {"question": label, "kind": "radio", "options": ["Yes", "No"], "answer": "Yes"}]})
    assert r.status_code == 200, r.text
    plan = await _plan(client, h, job_id, [field])
    assert [v["value"] for v in plan["values"]] == ["Yes"]


async def test_panel_answers_that_are_refused(client: httpx.AsyncClient) -> None:
    h, _ = await _setup(client)
    for bad in (
        {"question": "Are you an AI agent or bot?", "kind": "radio", "options": ["Yes", "No"],
         "answer": "No"},
        {"question": "Password", "kind": "password", "answer": "hunter2"},
        {"question": "Shift", "kind": "select", "options": ["Day", "Night"], "answer": "Dusk"},
    ):
        r = await client.post("/api/v1/extension/answers", headers=h, json={"answers": [bad]})
        assert r.status_code == 422, r.text
    plan = await _plan(client, h, None, [
        {"name": "b", "label": "Are you an AI agent or bot?", "kind": "radio",
         "required": True, "options": ["Yes", "No"]}])
    assert plan["escalations"][0]["always_ask"] is True


async def test_draft_quotes_the_resume_or_says_nothing(client: httpx.AsyncClient) -> None:
    h, _ = await _setup(client)
    bullets = [f["payload"]["text"].rstrip(".") for f in (await client.get(
        "/api/v1/profile/facts?kind=bullet", headers=h)).json()]

    async def draft(question: str, **extra: Any) -> dict[str, Any]:
        r = await client.post("/api/v1/extension/draft-answer", headers=h,
                              json={"question": question, **extra})
        assert r.status_code == 200, r.text
        return r.json()

    d = await draft("Describe your experience with Playwright test automation.")
    assert d["text"] and any(b in d["text"] for b in bullets)
    left = d["text"]
    for b in bullets:
        left = left.replace(b, "")
    assert left.strip(" .") == ""  # nothing but the resume's own lines
    none = await draft("What is your favourite sandwich and why?")
    assert none["text"] is None and none["reason"]
    assert (await draft("Describe your Playwright experience.", max_length=10))["text"] is None


async def test_users_cannot_reach_each_others_panel_data(client: httpx.AsyncClient) -> None:
    h, job_id = await _setup(client)
    other, _ = await _setup(client, email="other@example.com",
                            page_url="https://jobs.example.test/z/1")
    await client.post("/api/v1/extension/answers", headers=h, json={"answers": [
        {"question": "Favourite testing book?", "kind": "text", "answer": "Lessons Learned"}]})
    plan = await _plan(client, other, None, [
        {"name": "b", "label": "Favourite testing book?", "kind": "text", "required": True}])
    assert plan["values"] == []
    # The other user never opened this job, so they cannot shortlist it.
    r = await client.post(f"/api/v1/extension/jobs/{job_id}/save", headers=other)
    assert r.status_code == 404
