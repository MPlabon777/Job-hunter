"""Browser extension API: sign-in, job resolution, tailored materials, fill plans, and the
user's own submission record. The extension never submits; these tests check that the
backend only ever hands it verified information and leaves the rest to the user."""

from typing import Any

import httpx

from tests.conftest import register_and_login
from tests.integration.agent_helpers import ready_user

PAGE = "https://boards.example-ats.test/acme/jobs/4242?utm_source=board#apply"
DESCRIPTION = ("We are hiring a Senior SDET to own Playwright and Selenium automation in "
               "Python, build API tests with Postman, and keep CI/CD green with Jenkins. "
               "You will write SQL checks and mentor QA engineers on test automation.")

# The fields the mock ATS form shows, as the extension's content script reports them.
FIELDS: list[dict[str, Any]] = [
    {"name": "first_name", "label": "First name", "kind": "text", "required": True},
    {"name": "last_name", "label": "Last name", "kind": "text", "required": True},
    {"name": "email", "label": "Email", "kind": "email", "required": True},
    {"name": "phone", "label": "Phone", "kind": "tel", "required": True},
    {"name": "linkedin", "label": "LinkedIn profile", "kind": "url"},
    {"name": "resume", "label": "Resume/CV", "kind": "file", "required": True,
     "accept": ".pdf,.docx"},
    {"name": "cover_letter", "label": "Cover letter", "kind": "file", "accept": ".pdf,.docx"},
    {"name": "q_work_auth", "label": "Are you legally authorized to work in the United States?",
     "kind": "select", "required": True, "options": ["Yes", "No"]},
    {"name": "q_sponsorship",
     "label": "Will you now or in the future require sponsorship for employment visa status?",
     "kind": "radio", "required": True, "options": ["Yes", "No"]},
    {"name": "q_why", "label": "Why do you want to work at Acme?", "kind": "textarea"},
    {"name": "eeo_gender", "label": "Gender", "kind": "select",
     "options": ["Male", "Female", "Non-binary", "I don't wish to answer"]},
    {"name": "jh-12", "label": "Password", "kind": "password"},
    {"name": "g-recaptcha-response", "label": "g-recaptcha-response", "kind": "hidden",
     "required": True},
]


async def _ext_login(client: httpx.AsyncClient, email: str = "jane@example.com") -> dict[str, Any]:
    r = await client.post("/api/v1/extension/auth/login",
                          json={"email": email, "password": "correct horse battery"})
    assert r.status_code == 200, r.text
    body = r.json()
    return {"headers": {"Authorization": f"Bearer {body['access_token']}"},
            "refresh": body["refresh_token"]}


async def _profile(client: httpx.AsyncClient, h: dict[str, str]) -> None:
    r = await client.patch("/api/v1/profile", headers=h, json={
        "first_name": "Jane", "last_name": "Tester", "contact_email": "jane@example.com",
        "phone": "+1 555 0100", "linkedin_url": "https://www.linkedin.com/in/jane-tester"})
    assert r.status_code == 200, r.text


async def _resolve(client: httpx.AsyncClient, h: dict[str, str], **extra: Any) -> httpx.Response:
    body = {"page_url": PAGE, "title": "Senior SDET", "company": "Acme Inc.",
            "location": "Remote", "description_text": DESCRIPTION, **extra}
    return await client.post("/api/v1/extension/jobs/resolve", headers=h, json=body)


async def test_login_refresh_rotation_and_logout(client: httpx.AsyncClient) -> None:
    await register_and_login(client)
    tokens = await _ext_login(client)
    assert (await client.get("/api/v1/auth/me", headers=tokens["headers"])).status_code == 200

    r = await client.post("/api/v1/extension/auth/refresh",
                          json={"refresh_token": tokens["refresh"]})
    assert r.status_code == 200, r.text
    rotated = r.json()["refresh_token"]
    assert rotated != tokens["refresh"]
    # A used refresh token is refused, and its whole family is revoked.
    r = await client.post("/api/v1/extension/auth/refresh",
                          json={"refresh_token": tokens["refresh"]})
    assert r.status_code == 401
    r = await client.post("/api/v1/extension/auth/refresh", json={"refresh_token": rotated})
    assert r.status_code == 401

    fresh = await _ext_login(client)
    r = await client.post("/api/v1/extension/auth/logout",
                          json={"refresh_token": fresh["refresh"]})
    assert r.status_code == 204
    r = await client.post("/api/v1/extension/auth/refresh",
                          json={"refresh_token": fresh["refresh"]})
    assert r.status_code == 401


async def test_login_rejects_bad_password(client: httpx.AsyncClient) -> None:
    await register_and_login(client)
    r = await client.post("/api/v1/extension/auth/login",
                          json={"email": "jane@example.com", "password": "wrong password"})
    assert r.status_code == 401


async def test_endpoints_require_authentication(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/extension/jobs/resolve", json={"page_url": PAGE})
    assert r.status_code == 401
    r = await client.post("/api/v1/extension/fill-plan", json={"page_url": PAGE, "fields": []})
    assert r.status_code == 401


async def test_resolve_adds_page_once_and_shows_it_in_the_dashboard(
        client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    h = auth["headers"]
    r = await _resolve(client, h)
    assert r.status_code == 200, r.text
    first = r.json()
    assert first["created"] is True and first["company"] == "Acme Inc."
    assert first["application_id"] is None

    # The same page again, spelled with a different query and fragment, is the same job.
    r = await _resolve(client, h, page_url="https://boards.example-ats.test/acme/jobs/4242")
    assert r.json()["job_id"] == first["job_id"] and r.json()["created"] is False

    jobs = (await client.get("/api/v1/jobs", headers=h)).json()
    assert [j["id"] for j in jobs] == [first["job_id"]]
    assert jobs[0]["source"] == "browser_extension"
    detail = (await client.get(f"/api/v1/jobs/{first['job_id']}", headers=h)).json()
    assert "Playwright" in detail["required_skills"]


async def test_resolve_finds_a_discovered_job_by_its_apply_url(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    job = next(j for j in auth["jobs"].values() if j["apply_url"])
    r = await client.post("/api/v1/extension/jobs/resolve", headers=h,
                          json={"page_url": job["apply_url"] + "#form"})
    assert r.status_code == 200, r.text
    assert r.json()["job_id"] == job["id"] and r.json()["created"] is False


async def test_resolve_unknown_page_without_title_is_refused(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    r = await client.post("/api/v1/extension/jobs/resolve", headers=auth["headers"],
                          json={"page_url": "https://example.test/careers"})
    assert r.status_code == 422


async def test_materials_generated_from_verified_facts_then_reused(
        client: httpx.AsyncClient) -> None:
    auth = await ready_user(client, search=False)
    h = auth["headers"]
    await _profile(client, h)
    job_id = (await _resolve(client, h)).json()["job_id"]

    r = await client.post(f"/api/v1/extension/jobs/{job_id}/materials", headers=h,
                          json={"use_llm": False})
    assert r.status_code == 200, r.text
    first = r.json()
    assert first["problems"] == []
    resume, letter = first["resume"], first["cover_letter"]
    assert resume["status"] == "draft" and resume["reused"] is False
    assert resume["filename"] == "Jane_Tester_Resume.docx"
    assert letter["filename"] == "Jane_Tester_Cover_Letter.docx"
    assert "Acme" in letter["text_preview"]

    # The download paths the extension uses serve real .docx files.
    r = await client.get(resume["download_path"], headers=h)
    assert r.status_code == 200 and r.content[:2] == b"PK"
    r = await client.get(letter["download_path"], headers=h)
    assert r.status_code == 200 and r.content[:2] == b"PK"

    # A second visit reuses them instead of generating again.
    again = (await client.post(f"/api/v1/extension/jobs/{job_id}/materials", headers=h,
                               json={"use_llm": False})).json()
    assert again["resume"]["id"] == resume["id"] and again["resume"]["reused"] is True
    assert again["cover_letter"]["id"] == letter["id"]

    regenerated = (await client.post(f"/api/v1/extension/jobs/{job_id}/materials", headers=h,
                                     json={"use_llm": False, "regenerate": True})).json()
    assert regenerated["resume"]["id"] != resume["id"]


async def test_materials_without_verified_facts_reports_the_problem(
        client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    h = auth["headers"]
    job_id = (await _resolve(client, h)).json()["job_id"]
    r = await client.post(f"/api/v1/extension/jobs/{job_id}/materials", headers=h,
                          json={"use_llm": False})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["resume"] is None and out["problems"]


async def test_fill_plan_uses_only_verified_information(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client, search=False)
    h = auth["headers"]
    await _profile(client, h)
    await client.put("/api/v1/profile/answers", headers=h, json={
        "question_key": "work_authorization",
        "question_text": "Are you legally authorized to work in the United States?",
        "answer": "Yes"})
    job_id = (await _resolve(client, h)).json()["job_id"]
    docs = (await client.post(f"/api/v1/extension/jobs/{job_id}/materials", headers=h,
                              json={"use_llm": False})).json()

    r = await client.post("/api/v1/extension/fill-plan", headers=h, json={
        "job_id": job_id, "page_url": PAGE, "fields": FIELDS})
    assert r.status_code == 200, r.text
    plan = r.json()
    values = {v["name"]: v for v in plan["values"]}
    assert values["first_name"]["value"] == "Jane"
    assert values["email"]["value"] == "jane@example.com"
    assert values["linkedin"]["value"].startswith("https://www.linkedin.com/in/jane-tester")
    assert values["q_work_auth"] == {**values["q_work_auth"], "value": "Yes",
                                     "source": "saved_answer"}
    files = {f["name"]: f["document"] for f in plan["files"]}
    assert files["resume"]["id"] == docs["resume"]["id"]
    assert files["cover_letter"]["id"] == docs["cover_letter"]["id"]

    escalated = {e["name"]: e for e in plan["escalations"]}
    # No saved answer for sponsorship: the user answers it; nothing is guessed.
    assert escalated["q_sponsorship"]["required"] is True
    assert "q_sponsorship" not in values
    # Secret fields are never filled. The voluntary gender question has no saved answer, so it
    # gets the form's own "decline" option.
    assert values["eeo_gender"]["value"] == "I don't wish to answer"
    assert values["eeo_gender"]["source"] == "general_answer"
    assert "jh-12" not in values and "g-recaptcha-response" not in values
    assert plan["complete"] is False
    assert any("draft" in n for n in plan["notes"])

    # Once the sponsorship answer is saved, the form is complete.
    await client.put("/api/v1/profile/answers", headers=h, json={
        "question_key": "requires_sponsorship",
        "question_text": "Will you require visa sponsorship?", "answer": "No"})
    plan = (await client.post("/api/v1/extension/fill-plan", headers=h, json={
        "job_id": job_id, "page_url": PAGE, "fields": FIELDS})).json()
    assert {v["name"]: v["value"] for v in plan["values"]}["q_sponsorship"] == "No"
    assert plan["complete"] is True


async def test_fill_plan_can_require_approved_documents(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client, search=False)
    h = auth["headers"]
    await _profile(client, h)
    job_id = (await _resolve(client, h)).json()["job_id"]
    docs = (await client.post(f"/api/v1/extension/jobs/{job_id}/materials", headers=h,
                              json={"use_llm": False})).json()
    body = {"job_id": job_id, "page_url": PAGE, "fields": FIELDS, "allow_drafts": False}

    plan = (await client.post("/api/v1/extension/fill-plan", headers=h, json=body)).json()
    assert plan["files"] == []
    assert {e["name"] for e in plan["escalations"]} >= {"resume"}

    r = await client.post(f"/api/v1/resume-versions/{docs['resume']['id']}/decision",
                          headers=h, json={"approved": True})
    assert r.status_code == 200, r.text
    plan = (await client.post("/api/v1/extension/fill-plan", headers=h, json=body)).json()
    assert [f["document"]["status"] for f in plan["files"]] == ["approved"]
    assert not any("draft you have not approved" in n and "resume" in n for n in plan["notes"])


async def test_paused_automation_stops_auto_runs_but_not_clicks(
        client: httpx.AsyncClient) -> None:
    auth = await ready_user(client, search=False)
    h = auth["headers"]
    job_id = (await _resolve(client, h)).json()["job_id"]
    assert (await client.post("/api/v1/automation/pause", headers=h)).status_code == 200

    r = await client.post("/api/v1/extension/fill-plan", headers=h, json={
        "job_id": job_id, "page_url": PAGE, "fields": FIELDS, "trigger": "auto"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "automation_paused"
    r = await client.post(f"/api/v1/extension/jobs/{job_id}/materials", headers=h,
                          json={"use_llm": False, "trigger": "auto"})
    assert r.status_code == 409

    r = await client.post("/api/v1/extension/fill-plan", headers=h, json={
        "job_id": job_id, "page_url": PAGE, "fields": FIELDS, "trigger": "manual"})
    assert r.status_code == 200


async def test_mark_applied_records_the_users_submission_once(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client, search=False)
    h = auth["headers"]
    job_id = (await _resolve(client, h)).json()["job_id"]
    docs = (await client.post(f"/api/v1/extension/jobs/{job_id}/materials", headers=h,
                              json={"use_llm": False})).json()

    r = await client.post(f"/api/v1/extension/jobs/{job_id}/applied", headers=h, json={
        "page_url": PAGE, "resume_version_id": docs["resume"]["id"],
        "cover_letter_id": docs["cover_letter"]["id"]})
    assert r.status_code == 200, r.text
    applied = r.json()
    assert applied["status"] == "applied" and applied["submitted_at"]

    # Idempotent: a second click does not create a second application or event.
    r = await client.post(f"/api/v1/extension/jobs/{job_id}/applied", headers=h, json={})
    assert r.json()["application_id"] == applied["application_id"]

    detail = (await client.get(f"/api/v1/applications/{applied['application_id']}",
                               headers=h)).json()
    assert [e["to_status"] for e in detail["events"]] == ["discovered", "applied"]
    assert detail["events"][-1]["actor"] == "user"
    assert detail["events"][-1]["evidence"]["via"] == "browser_extension"

    # The fill plan and the resolver now warn before a second submission.
    plan = (await client.post("/api/v1/extension/fill-plan", headers=h, json={
        "job_id": job_id, "page_url": PAGE, "fields": FIELDS})).json()
    assert plan["already_applied"] is True and "already applied" in plan["notes"][0]
    resolved = (await _resolve(client, h)).json()
    assert resolved["application_status"] == "applied"


async def test_users_cannot_use_each_others_documents_or_applications(
        client: httpx.AsyncClient) -> None:
    jane = await ready_user(client, search=False)
    job_id = (await _resolve(client, jane["headers"])).json()["job_id"]
    docs = (await client.post(f"/api/v1/extension/jobs/{job_id}/materials",
                              headers=jane["headers"], json={"use_llm": False})).json()

    mallory = await register_and_login(client, email="mallory@example.com")
    h = mallory["headers"]
    # The shared job catalog entry is found, but Jane's documents are not offered.
    assert (await _resolve(client, h)).json()["job_id"] == job_id
    plan = (await client.post("/api/v1/extension/fill-plan", headers=h, json={
        "job_id": job_id, "page_url": PAGE, "fields": FIELDS})).json()
    assert plan["files"] == []
    r = await client.post("/api/v1/extension/fill-plan", headers=h, json={
        "job_id": job_id, "page_url": PAGE, "fields": FIELDS,
        "resume_version_id": docs["resume"]["id"]})
    assert r.status_code == 404
    r = await client.get(docs["resume"]["download_path"], headers=h)
    assert r.status_code == 404
    # Mallory's own resolve did not reveal that Jane applied or prepared anything.
    assert (await _resolve(client, h)).json()["application_id"] is None


GENERAL_FIELDS: list[dict[str, Any]] = [
    {"name": "q_why", "label": "Why do you want to work at Acme?", "kind": "textarea",
     "required": True},
    {"name": "q_about", "label": "Tell us about yourself", "kind": "textarea", "max_length": 300},
    {"name": "q_salary", "label": "What are your salary expectations?", "kind": "text"},
    {"name": "q_salary_n", "label": "Desired salary (USD)", "kind": "number", "required": True},
    {"name": "q_start", "label": "When can you start?", "kind": "select",
     "options": ["Immediately", "2 weeks", "Flexible / negotiable"]},
    {"name": "q_reloc", "label": "Are you willing to relocate?", "kind": "radio",
     "required": True, "options": ["Yes", "No"]},
    {"name": "q_custom", "label": "Describe a time you designed a Kafka consumer test harness.",
     "kind": "textarea", "required": True},
    {"name": "eeo_gender", "label": "Gender", "kind": "select",
     "options": ["Male", "Female", "Decline to self-identify"]},
    {"name": "eeo_race", "label": "Race", "kind": "select",
     "options": ["Asian (Not Hispanic or Latino)", "White (Not Hispanic or Latino)",
                 "Decline to self-identify"]},
    {"name": "eeo_veteran", "label": "Veteran status", "kind": "radio",
     "options": ["I identify as one or more of the classifications of protected veteran",
                 "I am not a protected veteran", "I don't wish to answer"]},
    {"name": "eeo_disability", "label": "Disability status", "kind": "select",
     "options": ["Yes, I have a disability (or previously had a disability)",
                 "No, I do not have a disability and have not had one in the past",
                 "I do not want to answer"]},
]


async def _plan(client: httpx.AsyncClient, h: dict[str, str], job_id: str,
                **extra: Any) -> dict[str, Any]:
    r = await client.post("/api/v1/extension/fill-plan", headers=h, json={
        "job_id": job_id, "page_url": PAGE, "fields": GENERAL_FIELDS, **extra})
    assert r.status_code == 200, r.text
    return r.json()


async def test_general_answers_for_common_questions(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client, search=False)
    h = auth["headers"]
    await _profile(client, h)
    job_id = (await _resolve(client, h)).json()["job_id"]
    facts = [f["payload"].get("text", "") for f in
             (await client.get("/api/v1/profile/facts", headers=h)).json()
             if f["kind"] == "bullet"]

    plan = await _plan(client, h, job_id)
    values = {v["name"]: v for v in plan["values"]}
    why = values["q_why"]
    assert why["source"] == "general_answer" and why["source_ref"] == "motivation"
    assert "Senior SDET role at Acme Inc." in why["value"]
    # The only experience claim is a verified bullet, quoted as it is.
    assert any(text and text.rstrip(".") in why["value"] for text in facts)
    assert len(values["q_about"]["value"]) <= 300
    assert values["q_salary"]["value"] == "Open to discussion"
    assert values["q_start"]["value"] == "Flexible / negotiable"
    # No saved answers yet: every voluntary demographic question is declined.
    assert values["eeo_gender"]["value"] == "Decline to self-identify"
    assert values["eeo_race"]["value"] == "Decline to self-identify"
    assert values["eeo_veteran"]["value"] == "I don't wish to answer"
    assert values["eeo_disability"]["value"] == "I do not want to answer"
    assert all(values[k]["sensitive"] for k in ("eeo_gender", "eeo_race"))

    # Questions that need the user's own facts or a number stay with the user.
    escalated = {e["name"] for e in plan["escalations"]}
    assert {"q_salary_n", "q_reloc", "q_custom"} <= escalated
    assert not {"q_why", "q_salary", "q_start"} & escalated
    assert any("general answers" in n for n in plan["notes"])

    # Turned off, the old behaviour returns: nothing general is filled.
    off = await _plan(client, h, job_id, general_answers=False)
    assert not any(v["source"] == "general_answer" for v in off["values"])
    assert "q_why" in {e["name"] for e in off["escalations"]}


async def test_written_questions_are_drafted_only_from_verified_facts(
        client: httpx.AsyncClient) -> None:
    auth = await ready_user(client, search=False)
    h = auth["headers"]
    await _profile(client, h)
    job_id = (await _resolve(client, h)).json()["job_id"]
    facts = [f["payload"].get("text", "") for f in
             (await client.get("/api/v1/profile/facts", headers=h)).json()
             if f["kind"] == "bullet"]
    fields = [
        {"name": "q_frame", "label": "Tell us about a time you improved a test automation "
         "framework.", "kind": "textarea", "required": True},
        {"name": "q_mentor", "label": "How do you approach mentoring junior engineers?",
         "kind": "textarea", "max_length": 200},
        {"name": "q_kafka", "label": "Describe a time you designed a Kafka consumer test "
         "harness.", "kind": "textarea", "required": True},
        {"name": "q_food", "label": "What is your favorite food and why?", "kind": "textarea",
         "required": True},
        {"name": "q_links", "label": "Please share links to your work", "kind": "textarea"},
    ]
    r = await client.post("/api/v1/extension/fill-plan", headers=h, json={
        "job_id": job_id, "page_url": PAGE, "fields": fields})
    assert r.status_code == 200, r.text
    plan = r.json()
    values = {v["name"]: v for v in plan["values"]}
    frame = values["q_frame"]
    assert frame["source"] == "drafted_answer"
    # Its only experience claims are verified bullets, quoted as they are.
    assert any(t and t.rstrip(".") in frame["value"] for t in facts), frame["value"]
    assert "Playwright" in frame["value"]
    assert len(values["q_mentor"]["value"]) <= 200
    assert "Mentored" in values["q_mentor"]["value"]
    # Not covered by the facts: left for the user, saying why.
    reasons = {e["name"]: e["reason"] for e in plan["escalations"]}
    assert "q_kafka" not in values and "Kafka" in reasons["q_kafka"]
    assert "q_food" not in values and "doesn't clearly cover" in reasons["q_food"]
    assert "q_links" not in values  # wants links, not prose
    assert any("Drafted 2 written answers" in n for n in plan["notes"])


async def test_saved_self_identification_answers_are_used(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client, search=False)
    h = auth["headers"]
    job_id = (await _resolve(client, h)).json()["job_id"]
    for key, answer in (("gender", "Male"), ("race_ethnicity", "South Asian | Asian"),
                        ("veteran_status", "I am not a protected veteran"),
                        ("disability_status", "No")):
        r = await client.put("/api/v1/profile/answers", headers=h, json={
            "question_key": key, "question_text": f"{key}?", "answer": answer,
            "sensitive": True, "reuse_allowed": True})
        assert r.status_code == 200, r.text

    values = {v["name"]: v for v in (await _plan(client, h, job_id))["values"]}
    assert values["eeo_gender"] == {**values["eeo_gender"], "value": "Male",
                                    "source": "saved_answer"}
    # No "South Asian" on this form, so the fallback "Asian" picks its option.
    assert values["eeo_race"]["value"] == "Asian (Not Hispanic or Latino)"
    assert values["eeo_veteran"]["value"] == "I am not a protected veteran"
    assert values["eeo_disability"]["value"] == (
        "No, I do not have a disability and have not had one in the past")


async def _greenhouse_job(job_id: str = "8329677") -> str:
    from datetime import UTC, datetime

    from app.db.session import get_sessionmaker
    from app.services import jobs as job_store
    from app.sources.base import NormalizedJob

    async with get_sessionmaker()() as session:
        source = await job_store.get_source(session, "greenhouse")
        url = f"https://boards.greenhouse.io/robinhood/jobs/{job_id}?t=gh_src=&gh_jid={job_id}"
        out = await job_store.upsert_job(session, NormalizedJob(
            source="greenhouse", source_job_id=job_id, company_name="Robinhood",
            company_board_token="robinhood", title="Senior SDET", location="Menlo Park, CA",
            description_text=DESCRIPTION, canonical_url=url, apply_url=url,
            ats_type="greenhouse"), source, datetime.now(UTC))
        await session.commit()
        return str(out.posting.id)


async def test_greenhouse_pages_match_by_job_id_not_url(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    h = auth["headers"]
    known = await _greenhouse_job()
    for url in ("https://job-boards.greenhouse.io/robinhood/jobs/8329677",
                "https://job-boards.greenhouse.io/robinhood/jobs/8329677?gh_src=abc#app",
                "https://boards.greenhouse.io/embed/job_app?for=robinhood&token=8329677",
                "https://robinhood.com/us/en/careers/openings/?gh_jid=8329677"):
        r = await client.post("/api/v1/extension/jobs/resolve", headers=h, json={
            "page_url": url, "title": "Scraped title", "company": "Robinhood",
            "description_text": "scraped page text"})
        assert r.status_code == 200, r.text
        assert r.json()["job_id"] == known and r.json()["created"] is False, url
    # The discovered posting, with its full description, is the one used.
    detail = (await client.get(f"/api/v1/jobs/{known}", headers=h)).json()
    assert detail["title"] == "Senior SDET" and detail["source"] == "greenhouse"


async def test_unknown_ats_job_is_added_once_whatever_the_url(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    h = auth["headers"]
    ids = set()
    for url in ("https://job-boards.greenhouse.io/coinbase/jobs/555",
                "https://boards.greenhouse.io/coinbase/jobs/555?gh_src=x",
                "https://jobs.lever.co/acme/0b6a3a5e-1234-4abc-9def-0123456789ab",
                "https://jobs.lever.co/acme/0b6a3a5e-1234-4abc-9def-0123456789ab/apply"):
        r = await client.post("/api/v1/extension/jobs/resolve", headers=h, json={
            "page_url": url, "title": "QA Engineer", "company": "Coinbase"})
        assert r.status_code == 200, r.text
        ids.add(r.json()["job_id"])
    assert len(ids) == 2  # one Greenhouse job, one Lever job
