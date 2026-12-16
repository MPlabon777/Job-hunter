"""Filtering, Research, Resume and Cover Letter agents through the API."""

import io
import re

import httpx
from docx import Document

from app.agents.cover_letter.agent import _Letter
from app.agents.filtering.agent import _LLMReview
from app.agents.resume.agent import _Rewrites
from app.llm.provider import FakeProvider
from tests.integration.agent_helpers import ready_user, use_llm


async def _verified_texts(client: httpx.AsyncClient, h: dict[str, str]) -> dict[str, dict]:  # type: ignore[type-arg]
    facts = (await client.get("/api/v1/profile/facts", headers=h)).json()
    return {f["id"]: f for f in facts if f["status"] == "verified"}


async def test_search_scores_new_jobs_and_explains(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    jobs = auth["jobs"]
    assert jobs and all(j["match_score"] is not None or j["match_category"] == "rejected"
                        for j in jobs.values())
    senior = jobs["Senior SDET"]
    match = (await client.get(f"/api/v1/jobs/{senior['id']}/match", headers=h)).json()
    assert match["hard_filter_passed"] is True
    assert match["score"] >= 55, match
    assert set(match["criteria"]) == {"skills", "experience", "responsibilities", "education",
                                      "location", "industry"}
    assert match["explanation"], "a score must come with its reasons"
    # Equivalence: Playwright/Selenium evidence satisfies "Test Automation".
    assert "Test Automation" not in match["explanation"]["not_evidenced_in_profile"]
    by_score = (await client.get("/api/v1/jobs?sort=score", headers=h)).json()
    scores = [j["match_score"] if j["match_score"] is not None else -1 for j in by_score]
    assert scores == sorted(scores, reverse=True)
    runs = (await client.get("/api/v1/agent-runs?agent=filtering", headers=h)).json()
    assert runs and runs[0]["status"] == "succeeded"
    detail = (await client.get(f"/api/v1/agent-runs/{runs[0]['id']}", headers=h)).json()
    assert any("Scored" in log["message"] for log in detail["logs"])


async def test_llm_equivalence_must_cite_a_verified_fact(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    job = auth["jobs"]["Senior SDET"]
    facts = await _verified_texts(client, h)
    real = next(fid for fid, f in facts.items() if f["kind"] == "bullet")
    fake = FakeProvider({_LLMReview: lambda _u: {
        "equivalences": [
            {"required_skill": "Docker", "fact_id": "00000000-0000-0000-0000-000000000000",
             "reason": "invented"},
            {"required_skill": "JMeter", "fact_id": real, "reason": "claimed"},
        ],
        "responsibilities_alignment": 0.8, "responsibilities_reason": "similar work"}})
    use_llm(fake)
    match = (await client.post(f"/api/v1/jobs/{job['id']}/match", headers=h,
                               json={"use_llm": True})).json()
    assert match["model"] == "fake"
    skills = match["criteria"]["skills"]
    evidence = " ".join(skills["evidence"])
    assert "Docker" not in evidence  # uncited claim ignored
    resp = match["criteria"]["responsibilities"]
    assert "AI review: similar work" in resp["evidence"]  # blended with the rule-based score


async def test_research_agent_extracts_sections(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    job = auth["jobs"]["Senior SDET"]
    r = await client.post(f"/api/v1/jobs/{job['id']}/analysis", headers=h, json={})
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["responsibilities"] and a["requirements"]["required"]
    assert "Playwright" in a["matched"]
    assert a["company_research"]["sources"]
    assert (await client.get(f"/api/v1/jobs/{job['id']}/analysis", headers=h)).json()["id"] \
        == a["id"]


async def test_resume_version_only_uses_verified_facts(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    job = auth["jobs"]["Senior SDET"]
    original = (await client.get(f"/api/v1/resumes/{auth['resume_id']}/download",
                                 headers=h)).content
    r = await client.post(f"/api/v1/jobs/{job['id']}/resume-versions", headers=h,
                          json={"use_llm": False})
    assert r.status_code == 201, r.text
    rv = r.json()
    assert rv["status"] == "draft"
    facts = await _verified_texts(client, h)
    assert rv["fact_ids"] and set(rv["fact_ids"]) <= set(facts)
    bullet_texts = {f["payload"].get("text") for f in facts.values() if f["kind"] == "bullet"}
    for job_block in rv["content"]["experience"]:
        for b in job_block["bullets"]:
            assert b["text"] in bullet_texts
    # The most relevant bullet (Playwright) is ranked first for an automation role.
    assert "Playwright" in rv["content"]["experience"][0]["bullets"][0]["text"]
    doc = Document(io.BytesIO((await client.get(
        f"/api/v1/resume-versions/{rv['id']}/download", headers=h)).content))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "JANE" in text.upper() and "Acme Payments" in text
    after = (await client.get(f"/api/v1/resumes/{auth['resume_id']}/download",
                              headers=h)).content
    assert after == original  # the original document is never modified
    second = (await client.post(f"/api/v1/jobs/{job['id']}/resume-versions", headers=h,
                                json={"use_llm": False})).json()
    assert second["id"] != rv["id"]
    versions = (await client.get(f"/api/v1/resume-versions?job_id={job['id']}",
                                 headers=h)).json()
    assert len(versions) == 2  # every generated version is kept


async def test_resume_rewrites_that_invent_claims_are_discarded(
    client: httpx.AsyncClient,
) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    job = auth["jobs"]["Senior SDET"]

    def rewrite(user: str) -> dict:  # type: ignore[type-arg]
        out = []
        for fid, text in re.findall(r"\[([0-9a-f-]{36})\] (.+)", user):
            if "Playwright" in text:
                out.append({"fact_id": fid, "text": "Built a Playwright framework that reduced "
                                                    "regression time by 35%."})
            elif "Mentored" in text:
                out.append({"fact_id": fid, "text": "Mentored 12 engineers on Kubernetes."})
        return {"bullets": out}

    use_llm(FakeProvider({_Rewrites: rewrite}))
    rv = (await client.post(f"/api/v1/jobs/{job['id']}/resume-versions", headers=h,
                            json={"use_llm": True})).json()
    all_text = " ".join(b["text"] for j in rv["content"]["experience"] for b in j["bullets"])
    assert "reduced regression time by 35%" in all_text  # faithful rephrase kept
    assert "Kubernetes" not in all_text and "12 engineers" not in all_text
    assert "Mentored 4 junior engineers." in all_text  # original wording restored


async def test_generators_require_verified_facts(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    job = auth["jobs"]["Senior SDET"]
    facts = await _verified_texts(client, h)
    for fid in facts:
        await client.patch(f"/api/v1/profile/facts/{fid}", headers=h, json={"status": "rejected"})
    r = await client.post(f"/api/v1/jobs/{job['id']}/resume-versions", headers=h, json={})
    assert r.status_code == 422
    r = await client.post(f"/api/v1/jobs/{job['id']}/cover-letters", headers=h, json={})
    assert r.status_code == 422


async def test_cover_letter_llm_validated_with_fallback(client: httpx.AsyncClient) -> None:
    auth = await ready_user(client)
    h = auth["headers"]
    job = auth["jobs"]["Senior SDET"]
    facts = await _verified_texts(client, h)
    playwright = next(fid for fid, f in facts.items()
                      if "Playwright framework" in (f["payload"].get("text") or ""))

    use_llm(FakeProvider({_Letter: lambda _u: {
        "body": "Dear team, I have 12 years of Kubernetes experience and led 40 engineers. "
                + "I build reliable automation. " * 10,
        "fact_ids_used": [playwright]}}))
    bad = (await client.post(f"/api/v1/jobs/{job['id']}/cover-letters", headers=h,
                             json={})).json()
    assert bad["model"] is None  # rule-based fallback
    assert "Kubernetes" not in bad["content"] and "Northwind Payments" in bad["content"]

    good_body = ("Dear Northwind Payments Hiring Team,\n\nI am applying for the Senior SDET role. "
                 "At Acme Payments I built a Playwright framework that cut regression time by "
                 "35%, and I would bring the same focus on reliable test automation for card "
                 "processing. I enjoy designing API tests and keeping CI pipelines fast and "
                 "trustworthy.\n\nSincerely,\nJane Tester")
    use_llm(FakeProvider({_Letter: lambda _u: {"body": good_body,
                                                "fact_ids_used": [playwright]}}))
    good = (await client.post(f"/api/v1/jobs/{job['id']}/cover-letters", headers=h,
                              json={"tone": "warm"})).json()
    assert good["model"] == "fake", good.get("validation_issues") or good
    assert good["content"] == good_body
    assert good["fact_ids"] == [playwright]

    edited = await client.post(f"/api/v1/cover-letters/{good['id']}/edits", headers=h,
                               json={"content": good_body + "\nP.S. Available from January."})
    assert edited.status_code == 201
    assert edited.json()["id"] != good["id"] and edited.json()["model"] == "user-edit"
    r = await client.post(f"/api/v1/cover-letters/{good['id']}/decision", headers=h,
                          json={"approved": True})
    assert r.json()["status"] == "approved"
    r = await client.post(f"/api/v1/cover-letters/{good['id']}/decision", headers=h,
                          json={"approved": False})
    assert r.status_code == 409  # decisions are final
    doc = await client.get(f"/api/v1/cover-letters/{good['id']}/download", headers=h)
    assert doc.status_code == 200 and doc.content[:2] == b"PK"
