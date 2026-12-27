"""Interviews, preparation, resume score, letter tone, PDFs, filters, likes, pay, companies."""

import io
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from pypdf import PdfReader

from app.agents.interview_prep.agent import _AIFeedback, _AIPrep
from app.db.session import get_sessionmaker
from app.llm.provider import FakeProvider
from app.services.interviews import remind
from tests.conftest import act_as, register_and_login
from tests.integration.agent_helpers import ready_user, use_llm

V1 = "/api/v1"


async def _applied(client: httpx.AsyncClient, auth: dict[str, Any], owner_conn: Any) -> str:
    """An application the user has already sent (set directly: sending has its own tests)."""
    job = next(iter(auth["jobs"].values()))
    r = await client.post(f"{V1}/jobs/{job['id']}/applications", headers=auth["headers"],
                          json={"use_llm": False})
    act_as(owner_conn, auth["user_id"])
    app_id = str(r.json()["application"]["id"])
    owner_conn.execute("UPDATE applications SET status = 'applied', submitted_at = now() "
                       "WHERE id = %s", (app_id,))
    return app_id


async def test_interview_calendar(client: httpx.AsyncClient, owner_conn: Any) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    app_id = await _applied(client, auth, owner_conn)
    now = datetime.now(UTC)
    start = now + timedelta(days=3)
    body = {"application_id": app_id, "starts_at": start.isoformat(), "kind": "video",
            "place": "https://meet.example/abc", "notes": "With Sam"}
    r = await client.post(f"{V1}/interviews", headers=h, json=body)
    assert r.status_code == 201, r.text
    booked = r.json()
    assert booked["status"] == "interview" and booked["place"] == "https://meet.example/abc"
    stored = owner_conn.execute("SELECT place, notes FROM interviews").fetchone()
    assert "meet.example" not in stored[0] and "Sam" not in stored[1]  # encrypted

    async def listed(a: datetime, b: datetime) -> int:
        r = await client.get(f"{V1}/interviews", headers=h, params={
            "start": a.isoformat(), "end": b.isoformat()})
        return len(r.json())

    assert await listed(now, now + timedelta(days=7)) == 1
    assert await listed(now, now + timedelta(days=2)) == 0
    file = await client.get(f"{V1}/interviews/{booked['id']}/calendar.ics", headers=h)
    assert file.headers["content-type"].startswith("text/calendar")
    assert "BEGIN:VEVENT" in file.text

    async def reminders() -> list[str]:
        async with get_sessionmaker()() as session:
            return [n.title for n in await remind(session, uuid.UUID(auth["user_id"]))]

    assert await reminders() == []  # still days away
    soon = (now + timedelta(hours=5)).isoformat()
    r = await client.patch(f"{V1}/interviews/{booked['id']}", headers=h, json={"starts_at": soon})
    assert r.status_code == 200 and r.json()["notes"] == "With Sam"
    first = await reminders()
    assert len(first) == 1 and first[0].startswith("Interview in about 5 hours: ")
    assert await reminders() == []  # once only

    settings = {"notification_settings": {"interview_reminders": False}}
    assert (await client.put(f"{V1}/preferences", headers=h, json=settings)).status_code == 200
    later = (now + timedelta(hours=9)).isoformat()
    await client.patch(f"{V1}/interviews/{booked['id']}", headers=h, json={"starts_at": later})
    assert await reminders() == []  # switched off

    assert (await client.delete(f"{V1}/interviews/{booked['id']}", headers=h)).status_code == 204
    assert (await client.get(f"{V1}/interviews", headers=h)).json() == []


async def test_interview_needs_a_sent_application_of_your_own(
    client: httpx.AsyncClient, owner_conn: Any
) -> None:
    auth = await ready_user(client)
    job = next(iter(auth["jobs"].values()))
    r = await client.post(f"{V1}/jobs/{job['id']}/applications", headers=auth["headers"],
                          json={"use_llm": False})
    body = {"application_id": r.json()["application"]["id"],
            "starts_at": datetime.now(UTC).isoformat()}
    r = await client.post(f"{V1}/interviews", headers=auth["headers"], json=body)
    assert r.status_code == 409  # not sent yet
    other = await register_and_login(client, email="other@example.com")
    r = await client.post(f"{V1}/interviews", headers=other["headers"], json=body)
    assert r.status_code == 404


async def test_interview_prep_keeps_only_supported_talking_points(
    client: httpx.AsyncClient,
) -> None:
    auth = await ready_user(client)
    h, job = auth["headers"], auth["jobs"]["Senior SDET"]
    url = f"{V1}/jobs/{job['id']}/interview-prep"
    assert (await client.get(url, headers=h)).status_code == 404
    plain = (await client.post(url, headers=h, json={"use_llm": False})).json()
    assert plain["model"] is None
    assert any("Playwright" in q["question"] and q["evidence"] for q in plain["questions"])

    facts = (await client.get(f"{V1}/profile/facts?kind=bullet", headers=h)).json()
    fact = next(f["id"] for f in facts if "Playwright" in f["payload"]["text"])
    use_llm(FakeProvider({_AIPrep: lambda _u: {"questions": [
        {"question": "How would you test card payments?", "why": "It is the product.",
         "fact_ids": [fact], "talking_point": "I built a Playwright framework that cut "
                                              "regression time by 35%."},
        {"question": "How do you run clusters?", "why": "Infrastructure.", "fact_ids": [fact],
         "talking_point": "I ran 40 Kubernetes clusters."}], "ask_them": ["Who owns testing?"]}}))
    ai = (await client.post(url, headers=h, json={})).json()
    points = {q["question"]: q["talking_point"] for q in ai["questions"]}
    assert points["How would you test card payments?"].endswith("35%.")
    assert points["How do you run clusters?"] is None  # not something the user did
    assert ai["ask_them"][0] == "Who owns testing?"
    assert (await client.get(url, headers=h)).json() == ai  # replaced, not duplicated

    other = await register_and_login(client, email="other@example.com")
    assert (await client.get(url, headers=other["headers"])).status_code == 404


async def test_practice_answers(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h, job = auth["headers"], auth["jobs"]["Senior SDET"]
    url = f"{V1}/jobs/{job['id']}/interview-prep/practice"
    body = {"question": "Tell me about yourself.", "answer": "I test software."}
    plain = (await client.post(url, headers=h, json=body)).json()
    assert plain["used_llm"] is False and plain["improve"]
    use_llm(FakeProvider({_AIFeedback: lambda _u: {"good": ["Clear."], "improve": ["Add a result."]}}))
    ai = (await client.post(url, headers=h, json=body)).json()
    assert ai == {"good": ["Clear."], "improve": ["Add a result."], "used_llm": True}


async def test_resume_from_scratch_then_score_and_tailor(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    h = auth["headers"]
    assert (await client.get(f"{V1}/profile/score", headers=h)).json()["score"] == 0
    assert (await client.post(f"{V1}/resumes/from-profile", headers=h)).status_code == 422
    r = await client.patch(f"{V1}/profile", headers=h, json={
        "first_name": "Zoë", "last_name": "Łukasik", "contact_email": "zoe@example.com"})
    assert r.status_code == 200
    job = {"title": "QA Engineer", "company": "Acme", "start": "2022-03", "end": None,
           "bullets": ["Automated API tests with Postman.", "Cut release checks by 2 days."]}
    r = await client.post(f"{V1}/profile/jobs", headers=h, json={**job, "end": "2021-01"})
    assert r.status_code == 422  # ends before it starts
    r = await client.post(f"{V1}/profile/jobs", headers=h, json=job)
    assert r.status_code == 201 and [f["kind"] for f in r.json()] == ["job", "bullet", "bullet"]
    assert all(f["status"] == "verified" for f in r.json())
    r = await client.post(f"{V1}/resumes/from-profile", headers=h)
    assert r.status_code == 201, r.text
    file = await client.get(f"{V1}/resumes/{r.json()['id']}/download", headers=h)
    assert file.content[:2] == b"PK"
    assert (await client.get(f"{V1}/profile/score", headers=h)).json()["score"] > 30

    await client.put(f"{V1}/preferences", headers=h, json={"target_titles": ["SDET"]})
    await client.post(f"{V1}/searches", headers=h)
    found = (await client.get(f"{V1}/jobs", headers=h)).json()[0]
    r = await client.post(f"{V1}/jobs/{found['id']}/resume-versions", headers=h,
                          json={"use_llm": False})
    assert r.status_code == 201, r.text
    pdf = await client.get(f"{V1}/resume-versions/{r.json()['id']}/download?format=pdf",
                           headers=h)
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf.content)).pages)
    assert "Zoë Łukasik" in text and "Cut release checks by 2 days." in text


async def test_letter_tone_preference_and_pdf(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h, job = auth["headers"], auth["jobs"]["Senior SDET"]
    r = await client.put(f"{V1}/preferences", headers=h, json={"cover_letter_tone": "shouty"})
    assert r.status_code == 422
    r = await client.put(f"{V1}/preferences", headers=h, json={"cover_letter_tone": "informal"})
    assert r.json()["cover_letter_tone"] == "informal"
    url = f"{V1}/jobs/{job['id']}/cover-letters"
    mine = (await client.post(url, headers=h, json={"use_llm": False})).json()
    assert mine["tone"] == "informal" and mine["content"].startswith("Hi ")
    once = (await client.post(url, headers=h, json={"use_llm": False, "tone": "formal"})).json()
    assert once["tone"] == "formal" and "Yours faithfully" in once["content"]
    # The pipeline behind Easy apply uses the preference too.
    r = await client.post(f"{V1}/jobs/{job['id']}/applications", headers=h, json={"use_llm": False})
    letter_id = r.json()["application"]["cover_letter_id"]
    letter = (await client.get(f"{V1}/cover-letters/{letter_id}", headers=h)).json()
    assert letter["tone"] == "informal"
    pdf = await client.get(f"{V1}/cover-letters/{letter_id}/download?format=pdf", headers=h)
    assert pdf.content[:5] == b"%PDF-"


async def test_job_filters(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    everything = (await client.get(f"{V1}/jobs", headers=h)).json()

    async def titles(**params: Any) -> set[str]:
        r = await client.get(f"{V1}/jobs", headers=h, params=params)
        assert r.status_code == 200, r.text
        return {j["title"] for j in r.json()}

    senior, lead = await titles(level="senior"), await titles(level="lead")
    assert "Senior SDET" in senior
    assert "Senior SDET" not in await titles(level="mid")
    assert await titles(level="mid") | senior | lead | await titles(level="entry") == {
        j["title"] for j in everything}
    paid = [j for j in everything if j["salary_max"]]
    top = max(int(float(j["salary_max"])) for j in paid)
    assert await titles(min_salary=top) == {
        j["title"] for j in paid if float(j["salary_max"]) >= top}
    assert await titles(min_salary=top + 1) == set()
    assert await titles(location="100%") == set()  # a literal, not a wildcard
    full = await titles(employment_type="full_time")
    assert full == {j["title"] for j in everything if j["employment_type"] == "full_time"}


async def test_likes_move_similar_jobs_up(client: httpx.AsyncClient, owner_conn: Any) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    before = (await client.get(f"{V1}/easy-apply", headers=h)).json()["matches"]
    assert len(before) >= 2 and all(m["like_reasons"] == [] for m in before)
    act_as(owner_conn, auth["user_id"])
    owner_conn.execute("UPDATE job_matches SET score = 70 WHERE score IS NOT NULL")
    last = (await client.get(f"{V1}/easy-apply", headers=h)).json()["matches"][-1]
    # Three more jobs like the last one, all liked.
    owner_conn.execute("""
        INSERT INTO job_postings (id, company_id, source_id, source_job_id, canonical_url, title,
          remote_type, required_skills, discovered_at, last_seen_at, status, dedup_key, content_hash)
        SELECT gen_random_uuid(), company_id, source_id, 'like-' || n, 'https://x.test/' || n,
          title, remote_type, required_skills, now(), now(), 'closed', 'like-' || n, 'h'
        FROM job_postings, generate_series(1, 3) n WHERE id = %s""", (last["job_id"],))
    owner_conn.execute("""
        INSERT INTO user_job_states (user_id, job_posting_id, state)
        SELECT %s, id, 'shortlisted' FROM job_postings WHERE source_job_id LIKE 'like-%%'""",
                       (auth["user_id"],))
    after = (await client.get(f"{V1}/easy-apply", headers=h)).json()["matches"]
    ranked = [m["job_id"] for m in after if m["one_tap"] == last["one_tap"]]
    assert ranked[0] == last["job_id"]
    assert next(m for m in after if m["job_id"] == last["job_id"])["like_reasons"]
    assert {m["job_id"] for m in after} == {m["job_id"] for m in before}  # reordered only


async def test_salaries_and_companies(client: httpx.AsyncClient, owner_conn: Any) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    owner_conn.execute("UPDATE job_postings SET salary_min = NULL, salary_max = NULL")
    owner_conn.execute("""
        INSERT INTO job_postings (id, source_id, source_job_id, canonical_url, title, location,
          salary_min, salary_max, salary_currency, required_skills, discovered_at, last_seen_at,
          status, dedup_key, content_hash)
        SELECT gen_random_uuid(), (SELECT id FROM job_sources WHERE kind = 'mock'), 'pay-' || n,
          'https://x.test/p' || n, CASE WHEN n %% 2 = 0 THEN 'Senior Baker' ELSE 'Baker' END,
          'Austin, TX', n * 10000, n * 10000, 'USD', '{}', now(), now(), 'active', 'p' || n, 'h'
        FROM generate_series(5, 9) n""", ())
    pay = (await client.get(f"{V1}/salaries", headers=h)).json()
    assert pay["postings"] == 5
    assert pay["titles"] == [{"title": "Baker", "postings": 5, "median": 70000, "low": 60000,
                              "high": 80000}]
    r = (await client.get(f"{V1}/salaries", headers=h, params={"location": "Boston"})).json()
    assert r["postings"] == 0 and r["overall"] is None

    companies = (await client.get(f"{V1}/companies", headers=h)).json()
    one = next(c for c in companies if c["open_jobs"])
    jobs = (await client.get(f"{V1}/jobs", headers=h, params={"company_id": one["id"]})).json()
    assert len(jobs) == one["open_jobs"] and {j["company"] for j in jobs} == {one["name"]}
    if not one["can_follow"]:
        r = await client.put(f"{V1}/companies/{one['id']}/follow", headers=h)
        assert r.status_code == 409
    owner_conn.execute("UPDATE companies SET ats_type = 'lever', ats_board_token = 'x' "
                       "WHERE id = %s", (one["id"],))
    for _ in range(2):  # following twice is the same as once
        r = await client.put(f"{V1}/companies/{one['id']}/follow", headers=h)
        assert r.status_code == 204
    found = (await client.get(f"{V1}/companies", headers=h, params={"q": one["name"]})).json()
    assert found[0]["followed"] and found[0]["can_follow"]
