"""ATS adapters end to end: the orchestrator fills and submits look-alikes of Lever, Ashby,
Workable, SmartRecruiters, BambooHR and Jobvite in a real headless browser, stops at account
walls (Workday, iCIMS) and at CAPTCHA challenges, and never treats an invisible CAPTCHA as a
reason to stop."""

import uuid
from typing import Any

import httpx
import pytest

from app.agents.orchestrator import auto_prepare
from app.automation.adapters.registry import adapter_for, can_submit_unattended
from app.core.config import get_settings
from app.db.session import get_sessionmaker
from app.services.discovery import run_discovery
from app.sources.mock import MockAdapter
from mock_sites import ats as mock_ats
from tests.integration.agent_helpers import ready_user
from tests.integration.test_application_agent import DESCRIPTION, ats_url, reset_ats

__all__ = ["ats_url", "reset_ats"]  # fixtures shared with the mock ATS agent tests

PASSWORD = "correct horse battery"
ANSWERS = (
    ("work_authorization", "Are you authorized to work in the US?", "Yes"),
    ("requires_sponsorship", "Do you require visa sponsorship?", "No"),
    ("privacy_consent", "I consent to the processing of my personal data for this "
                        "application.", "Yes"),
)


async def _user_with_family_job(client: httpx.AsyncClient, ats_url: str, family: str,
                                job_id: str, mode: str = "autonomous") -> dict[str, Any]:
    auth = await ready_user(client, search=False)
    h = auth["headers"]
    for key, q, a in ANSWERS:
        r = await client.put("/api/v1/profile/answers", headers=h, json={
            "question_key": key, "question_text": q, "answer": a, "reuse_allowed": True})
        assert r.status_code == 200, r.text
    body: dict[str, Any] = {"automation_mode": mode}
    if mode == "autonomous":
        body["current_password"] = PASSWORD
    assert (await client.put("/api/v1/automation", headers=h, json=body)).status_code == 200
    job = {"id": job_id, "company": "Northwind Payments", "token": f"{family}-mock",
           "title": "Senior SDET", "location": "Remote", "employment": "Full-time",
           "salary": [120000, 150000], "hours_ago": 3, "description": DESCRIPTION}
    async with get_sessionmaker()() as session:
        await run_discovery(session, uuid.UUID(auth["user_id"]),
                            {"mock": MockAdapter(ats_url, jobs=[job])})
        await session.commit()
    jobs = (await client.get("/api/v1/jobs", headers=h)).json()
    auth["job"] = next(j for j in jobs if j["apply_url"].endswith(job_id))
    return auth


async def _approve_documents(client: httpx.AsyncClient, auth: dict[str, Any]) -> dict[str, Any]:
    h = auth["headers"]
    r = await client.post(f"/api/v1/jobs/{auth['job']['id']}/applications", headers=h,
                          json={"use_llm": False, "force": True})
    app = r.json()["application"]
    r = await client.post(f"/api/v1/applications/{app['id']}/documents/decision", headers=h,
                          json={"approved": True})
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


# Per family: the submitted fields that must carry the user's verified answers.
EXPECTED: dict[str, dict[str, str]] = {
    "lever": {"name": "Jane Q Tester", "email": "jane.tester@example.com",
              "cards[5b1c][field0]": "Yes", "cards[5b1c][field1]": "No"},
    "ashby": {"name": "Jane Q Tester", "email": "jane.tester@example.com", "auth": "yes",
              "sponsor": "no"},
    "workable": {"firstname": "Jane", "lastname": "Q Tester", "QA_1": "yes", "QA_2": "no",
                 "privacy_policy": "on"},
    "smartrecruiters": {"first-name-input": "Jane", "email": "jane.tester@example.com",
                        "confirm-email-input": "jane.tester@example.com", "auth": "Yes",
                        "sponsor": "No"},
    "bamboohr": {"firstName": "Jane", "email": "jane.tester@example.com", "authorized": "Yes"},
    "jobvite": {"firstName": "Jane", "lastName": "Q Tester", "sponsorship": "No"},
}


@pytest.mark.parametrize("family", list(EXPECTED))
async def test_autonomous_submission_on_each_ats_family(client: httpx.AsyncClient,
                                                        ats_url: str, family: str) -> None:
    auth = await _user_with_family_job(client, ats_url, family, f"{family}-1")
    adapter = adapter_for(auth["job"]["apply_url"])
    assert adapter is not None and adapter.name == family
    out = await _approve_documents(client, auth)
    assert out["application"]["status"] == "applied", out
    assert out["steps"][-2:] == ["fill_preview", "submit"]
    assert len(mock_ats.SUBMISSIONS) == 1
    sent = mock_ats.SUBMISSIONS[0]
    assert sent["job"] == f"{family}-mock/{family}-1"
    for key, value in EXPECTED[family].items():
        assert sent["fields"].get(key) == value, (key, sent["fields"])
    assert sent["files"], "the approved resume was attached"
    # Nothing the user did not confirm: an optional "current company" stays empty. Salary gets
    # the general answer the user asked for, never a number.
    assert not sent["fields"].get("org")
    assert sent["fields"].get("CA_2") in (None, "", "Open to discussion")


async def test_multi_step_form_is_filled_step_by_step(client: httpx.AsyncClient,
                                                      ats_url: str) -> None:
    auth = await _user_with_family_job(client, ats_url, "smartrecruiters", "steps-1",
                                       mode="assisted")
    out = await _approve_documents(client, auth)
    assert out["status"] == "awaiting_submission_approval", out
    answers = {a["field_label"]: a["answer"] for a in (await client.get(
        f"/api/v1/applications/{out['application']['id']}/answers",
        headers=auth["headers"])).json()}
    # Both steps were read: identity on step one, screening questions on step two.
    assert answers["First name"] == "Jane"
    assert answers["Are you legally authorized to work in the United States?"] == "Yes"
    assert mock_ats.SUBMISSIONS == []  # assisted: nothing sent before approval


@pytest.mark.parametrize("family", ["workday", "icims"])
async def test_account_walls_stop_and_ask_the_user(client: httpx.AsyncClient, ats_url: str,
                                                   family: str) -> None:
    auth = await _user_with_family_job(client, ats_url, family, f"{family}-1")
    assert not can_submit_unattended(auth["job"]["apply_url"])
    out = await _approve_documents(client, auth)
    assert out["status"] == "halted"
    assert "account" in out["halt_reason"] or "sign" in out["halt_reason"].lower()
    detail = (await client.get(f"/api/v1/applications/{out['application']['id']}",
                               headers=auth["headers"])).json()
    assert detail["approvals"][0]["kind"] == "manual_action"
    assert mock_ats.SUBMISSIONS == []


async def test_autonomous_runs_skip_jobs_behind_an_account_wall(client: httpx.AsyncClient,
                                                                ats_url: str) -> None:
    auth = await _user_with_family_job(client, ats_url, "workday", "wd-1")
    await client.put("/api/v1/automation", headers=auth["headers"], json={
        "auto_prepare_applications": True, "max_auto_prepare_per_run": 5,
        "daily_application_limit": 10})
    async with get_sessionmaker()() as session:
        picks = await auto_prepare.candidates(session, uuid.UUID(auth["user_id"]))
    assert uuid.UUID(auth["job"]["id"]) not in picks


@pytest.mark.parametrize("family", ["lever", "ashby"])
async def test_captcha_challenge_after_submit_stops_without_sending(
        client: httpx.AsyncClient, ats_url: str, family: str,
        monkeypatch: pytest.MonkeyPatch) -> None:
    # The form loads only an invisible check, so filling goes ahead; when Submit is clicked
    # the site asks for a puzzle instead. Ashby's page also posts telemetry on the click,
    # which must not be mistaken for the submission.
    monkeypatch.setattr(get_settings(), "submit_timeout_seconds", 4.0)
    auth = await _user_with_family_job(client, ats_url, family, "challenge-1")
    out = await _approve_documents(client, auth)
    assert out["status"] == "halted" and "CAPTCHA" in out["halt_reason"], out
    assert out["application"]["status"] == "ready_to_submit"
    detail = (await client.get(f"/api/v1/applications/{out['application']['id']}",
                               headers=auth["headers"])).json()
    assert detail["approvals"][0]["kind"] == "manual_action"
    assert mock_ats.SUBMISSIONS == []


def test_adapters_recognize_real_hosts() -> None:
    cases = {
        "https://jobs.lever.co/acme/1234/apply": ("lever", True),
        "https://jobs.ashbyhq.com/acme/1234/application": ("ashby", True),
        "https://apply.workable.com/acme/j/ABC123/apply/": ("workable", True),
        "https://jobs.smartrecruiters.com/Acme/7440001-qa-engineer": ("smartrecruiters", True),
        "https://acme.bamboohr.com/careers/42": ("bamboohr", False),
        "https://jobs.jobvite.com/acme/job/oAbC/apply": ("jobvite", False),
        "https://acme.wd5.myworkdayjobs.com/en-US/careers/job/QA_R123/apply": ("workday", False),
        "https://acme.taleo.net/careersection/2/jobapply.ftl?job=1": ("taleo", False),
        "https://careers-acme.icims.com/jobs/1234/qa/login": ("icims", False),
        "https://job-boards.greenhouse.io/acme/jobs/1": ("greenhouse", True),
    }
    for url, (name, unattended) in cases.items():
        adapter = adapter_for(url)
        assert adapter is not None and adapter.name == name, url
        assert can_submit_unattended(url) is unattended, url
    assert adapter_for("https://careers.example.com/apply") is None


# --- review follow-ups: CAPTCHAs, site errors, multi-step edge cases, iCIMS guest forms ----

async def test_invisible_captchas_never_stop_the_agent(client: httpx.AsyncClient,
                                                       ats_url: str) -> None:
    # A button-bound reCAPTCHA and an on-screen invisible reCAPTCHA frame ask nothing of a
    # person: the agent fills and submits.
    auth = await _user_with_family_job(client, ats_url, "lever", "invis-1")
    out = await _approve_documents(client, auth)
    assert out["application"]["status"] == "applied", out
    assert len(mock_ats.SUBMISSIONS) == 1


async def test_visible_captcha_on_the_form_stops_before_filling(client: httpx.AsyncClient,
                                                                ats_url: str) -> None:
    auth = await _user_with_family_job(client, ats_url, "lever", "captchav-1")
    out = await _approve_documents(client, auth)
    assert out["status"] == "halted" and "CAPTCHA" in out["halt_reason"], out
    app_id = out["application"]["id"]
    answers = (await client.get(f"/api/v1/applications/{app_id}/answers",
                                headers=auth["headers"])).json()
    assert answers == []  # nothing was filled
    assert mock_ats.SUBMISSIONS == []


async def test_site_error_after_submit_is_reported_not_left_uncertain(
        client: httpx.AsyncClient, ats_url: str) -> None:
    # Single-page apps answer 200 and show their own error; that is a rejection.
    auth = await _user_with_family_job(client, ats_url, "workable", "reject-1")
    out = await _approve_documents(client, auth)
    assert out["application"]["status"] == "failed", out
    detail = (await client.get(f"/api/v1/applications/{out['application']['id']}",
                               headers=auth["headers"])).json()
    events = " ".join(str(e) for e in detail.get("events", []))
    assert "already applied" in events or "already applied" in str(out)
    assert mock_ats.SUBMISSIONS == []


async def test_required_question_on_step_two_goes_to_the_user(client: httpx.AsyncClient,
                                                              ats_url: str) -> None:
    auth = await _user_with_family_job(client, ats_url, "smartrecruiters", "extraq-1")
    out = await _approve_documents(client, auth)
    assert out["status"] == "halted" and "question" in out["halt_reason"], out
    detail = (await client.get(f"/api/v1/applications/{out['application']['id']}",
                               headers=auth["headers"])).json()
    asked = detail["approvals"][0]
    assert asked["kind"] == "questions"
    labels = [q["label"] for q in asked["payload_snapshot"]["questions"]]
    assert labels == ["How many years of Kafka consumer testing do you have?"]
    assert mock_ats.SUBMISSIONS == []


async def test_multi_step_assisted_preview_then_approval_submits(client: httpx.AsyncClient,
                                                                 ats_url: str) -> None:
    # Step two renders late; the approved preview is replayed and must match exactly.
    auth = await _user_with_family_job(client, ats_url, "smartrecruiters", "slowstep-1",
                                       mode="assisted")
    out = await _approve_documents(client, auth)
    assert out["status"] == "awaiting_submission_approval", out
    r = await client.post(f"/api/v1/applications/{out['application']['id']}/submission/decision",
                          headers=auth["headers"], json={"approved": True})
    assert r.status_code == 200, r.text
    assert r.json()["application"]["status"] == "applied", r.json()
    assert len(mock_ats.SUBMISSIONS) == 1


async def test_icims_guest_form_is_filled_but_never_picked_for_autonomous_runs(
        client: httpx.AsyncClient, ats_url: str) -> None:
    auth = await _user_with_family_job(client, ats_url, "icims", "guest-1", mode="assisted")
    out = await _approve_documents(client, auth)
    assert out["status"] == "awaiting_submission_approval", out
    assert not can_submit_unattended(auth["job"]["apply_url"])
    assert mock_ats.SUBMISSIONS == []
