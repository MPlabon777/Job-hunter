"""End-to-end test of the browser extension in a real Chromium, against a running API and the
mock ATS (never a real employer).

    # API on :8000 and mock ATS on :8100, e.g. `docker compose up` or
    #   uvicorn app.main:app --port 8000 ; uvicorn mock_sites.ats:app --port 8100
    cd backend && uv run python ../e2e/extension_e2e.py [--shots DIR]

It registers a fresh user with a verified synthetic resume, signs in through the extension's
own popup, opens an application form, and checks that the extension:
  - fills profile fields and saved answers, and attaches a tailored resume and cover letter;
  - answers common questions ("why us", salary) generally and uses the self-identification
    answers the user saved in the popup;
  - leaves a question it has no answer for to the user;
  - does not submit anything by itself;
  - shows how well a posting fits, only when asked, and saves the job;
  - fills in and remembers answers given in the panel, so the next form needs nothing;
and that after the user answers and clicks submit, the employer receives the documents and
Job-Hunter records the application as applied.
"""

import argparse
import os
import re
import sys
import tempfile
import time
from pathlib import Path

import httpx
from playwright.sync_api import BrowserContext, Page, expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from tests.fixtures.resumes import SAMPLE_TEXT_RESUME  # noqa: E402

API = os.environ.get("API_URL", "http://localhost:8000")
ATS = os.environ.get("ATS_URL", "http://localhost:8100")
EXTENSION = Path(os.environ.get("EXTENSION_DIR") or ROOT / "extension")
PASSWORD = "correct horse battery staple"


def prepare_user(email: str) -> dict[str, str]:
    with httpx.Client(base_url=API, timeout=60) as c:
        assert c.post("/api/v1/auth/register", json={"email": email, "password": PASSWORD}
                      ).status_code == 201
        token = c.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD}
                       ).json()["access_token"]
        h = {"Authorization": f"Bearer {token}"}
        r = c.post("/api/v1/resumes", headers=h,
                   files={"file": ("resume.txt", SAMPLE_TEXT_RESUME.encode(), "text/plain")})
        assert r.status_code == 201, r.text
        assert c.post(f"/api/v1/resumes/{r.json()['id']}/parse", headers=h).status_code == 200
        assert c.post("/api/v1/profile/facts/verify-all", headers=h).status_code == 200
        r = c.patch("/api/v1/profile", headers=h, json={
            "first_name": "Jane", "last_name": "Tester", "contact_email": email,
            "phone": "+1 555 0100", "location": "Austin, TX",
            "linkedin_url": "https://www.linkedin.com/in/jane-tester"})
        assert r.status_code == 200, r.text
        r = c.put("/api/v1/profile/answers", headers=h, json={
            "question_key": "work_authorization",
            "question_text": "Are you legally authorized to work in the United States?",
            "answer": "Yes"})
        assert r.status_code == 200, r.text
        r = c.put("/api/v1/profile/answers", headers=h, json={
            "question_key": "consent_future",
            "question_text": "I agree that my details may be kept for future openings",
            "answer": "Yes"})
        assert r.status_code == 200, r.text
        return h


def extension_id(ctx: BrowserContext) -> str:
    workers = ctx.service_workers or [ctx.wait_for_event("serviceworker", timeout=15000)]
    return workers[0].url.split("/")[2]


def shot(page: Page, shots: Path | None, name: str) -> None:
    if shots:
        page.screenshot(path=str(shots / f"{name}.png"), full_page=True)


def run(shots: Path | None) -> None:
    email = f"ext-{int(time.time())}@example.com"
    headers = prepare_user(email)
    httpx.post(f"{ATS}/api/reset")
    job_path = f"/acme-robotics/jobs/ext-{int(time.time())}"

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="jh-ext-"), channel="chromium", headless=True,
            executable_path=os.environ.get("CHROME_PATH") or None,
            viewport={"width": 1280, "height": 1000},
            args=[f"--disable-extensions-except={EXTENSION}", f"--load-extension={EXTENSION}",
                  # A company career site on a domain of its own (served by the mock ATS).
                  "--host-resolver-rules=MAP careers.northwind.test 127.0.0.1"])
        ctx.set_default_timeout(30000)
        ext_id = extension_id(ctx)

        # Sign in through the extension's own popup.
        popup = ctx.new_page()
        popup.goto(f"chrome-extension://{ext_id}/src/popup/popup.html")
        popup.get_by_label("Job-Hunter server").fill(API)
        popup.get_by_label("Email").fill(email)
        popup.get_by_label("Password").fill(PASSWORD)
        popup.get_by_role("button", name="Sign in").click()
        expect(popup.get_by_text(f"Signed in as {email}")).to_be_visible()
        expect(popup.get_by_label("Fill application forms as soon as I open them")).to_be_checked()
        expect(popup.get_by_label("Attach tailored documents before I approve them")
               ).to_be_checked()
        popup.get_by_label("Let AI rephrase documents (checked against my verified facts)"
                           ).uncheck()  # no LLM key in tests: use the deterministic path
        expect(popup.get_by_text("Saved.")).to_be_visible()
        expect(popup.get_by_label("Answer common questions generally")).to_be_checked()
        # Voluntary self-identification answers, saved to the user's own profile.
        popup.get_by_label("Gender").fill("Male")
        popup.get_by_label("Veteran status").fill("I am not a protected veteran")
        popup.get_by_label("Race / ethnicity").fill("South Asian | Asian")
        popup.get_by_role("button", name="Save answers").click()
        expect(popup.get_by_text("Saved 3 answers.")).to_be_visible()
        popup.close()

        # Open an application form: the extension fills it on its own.
        page = ctx.new_page()
        page.goto(f"{ATS}{job_path}")
        panel = page.locator("#job-hunter-panel")
        expect(panel.get_by_text("Review the page, then submit it yourself")).to_be_visible(
            timeout=60000)
        shot(page, shots, "01-filled-by-extension")

        expect(page.locator("#first_name")).to_have_value("Jane")
        expect(page.locator("#last_name")).to_have_value("Tester")
        expect(page.locator("#email")).to_have_value(email)
        expect(page.locator("#phone")).to_have_value("+1 555 0100")
        expect(page.locator("#linkedin")).to_have_value(
            "https://www.linkedin.com/in/jane-tester")
        expect(page.locator("#q_work_auth")).to_have_value("Yes")
        files = page.evaluate("""() => ({
            resume: [...document.querySelector('#resume').files].map(f => [f.name, f.size]),
            letter: [...document.querySelector('#cover_letter').files].map(f => [f.name, f.size]),
        })""")
        assert files["resume"][0][0] == "Jane_Tester_Resume.docx", files
        assert files["letter"][0][0] == "Jane_Tester_Cover_Letter.docx", files
        assert files["resume"][0][1] > 1000 and files["letter"][0][1] > 1000, files
        # Common questions get general answers built from the job and verified facts.
        why = page.locator("#q_why").input_value()
        assert "Senior SDET role at Acme Robotics" in why, why
        expect(page.locator("#q_salary")).to_have_value("Open to discussion")
        # A checkbox the plan says to tick really is ticked (a synthetic click used to undo it).
        expect(page.locator("input[name=consent_future]")).to_be_checked()
        expect(panel.get_by_text("General answers (2)")).to_be_visible()

        # Left for the user: the sponsorship question (no saved answer) and the EEO questions.
        expect(panel.get_by_text("Needs you (1)")).to_be_visible()
        expect(panel.get_by_text("Not in your answer profile yet")).to_be_visible()
        expect(page.locator("input[name=q_sponsorship]:checked")).to_have_count(0)
        # Self-identification comes from the answers the user saved in the popup.
        expect(page.locator("#eeo_gender")).to_have_value("Male")
        expect(page.locator("#eeo_veteran")).to_have_value("I am not a protected veteran")
        assert page.locator("fieldset[data-jh-needs-you]").count() == 1
        expect(panel.get_by_text("is a draft you have not approved yet").first).to_be_visible()

        # At a narrow width the panel may sit over a field; focusing that field moves it away.
        page.set_viewport_size({"width": 1100, "height": 900})
        select = page.locator("#q_work_auth")
        select.scroll_into_view_if_needed()
        select.focus()
        expect(panel.get_by_role("button", name="Expand")).to_be_visible()
        select.click(trial=True)  # nothing covers it: Playwright would refuse the click
        panel.get_by_role("button", name="Expand").click()
        expect(panel.get_by_role("button", name="Minimize")).to_be_visible()
        page.set_viewport_size({"width": 1280, "height": 1000})

        # Nothing was submitted by the extension.
        time.sleep(1)
        assert httpx.get(f"{ATS}/api/submissions").json() == []

        # The user answers the remaining question and submits.
        page.locator("input[name=q_sponsorship][value=No]").check()
        page.locator("#submit_app").click()
        expect(page.get_by_text("Thank you for applying!")).to_be_visible()
        shot(page, shots, "02-submitted-by-user")

        subs = httpx.get(f"{ATS}/api/submissions").json()
        assert len(subs) == 1, subs
        assert subs[0]["files"] == {"resume": "Jane_Tester_Resume.docx",
                                    "cover_letter": "Jane_Tester_Cover_Letter.docx"}, subs
        assert subs[0]["fields"]["first_name"] == "Jane"
        assert subs[0]["fields"]["q_work_auth"] == "Yes"
        assert subs[0]["fields"]["q_sponsorship"] == "No"
        assert subs[0]["fields"]["eeo_gender"] == "Male"
        assert subs[0]["fields"]["q_salary"] == "Open to discussion"
        assert subs[0]["fields"]["consent_future"] == "yes"

        # Job-Hunter recorded the user's submission.
        deadline = time.time() + 10
        apps: list = []
        while time.time() < deadline:
            apps = httpx.get(f"{API}/api/v1/applications", headers=headers).json()
            if apps and apps[0]["status"] == "applied":
                break
            time.sleep(0.5)
        assert apps and apps[0]["status"] == "applied", apps

        # Opening the same job again warns before a second submission.
        page.goto(f"{ATS}{job_path}")
        expect(panel.get_by_text("You already applied to this job")).to_be_visible(timeout=60000)
        shot(page, shots, "03-already-applied-warning")

        # Custom dropdowns, as on Greenhouse's newer boards (react-select markup).
        remix = ctx.new_page()
        remix.goto(f"{ATS}/acme-robotics/jobs/remix-{int(time.time())}")
        rpanel = remix.locator("#job-hunter-panel")
        expect(rpanel.get_by_text("Review the page, then submit it yourself")).to_be_visible(
            timeout=60000)
        shot(remix, shots, "04-custom-dropdowns")
        values = remix.evaluate("""() => Object.fromEntries(
            [...document.querySelectorAll('input[type=hidden]')].map(i => [i.name, i.value]))""")
        assert values["q_work_auth"] == "Yes", values
        assert values["eeo_gender"] == "Male", values
        assert values["eeo_veteran"] == "I am not a protected veteran", values
        # The more specific saved preference is offered here, so it is used.
        assert values["eeo_race"] == "South Asian", values
        expect(remix.locator(".select__single-value")).to_have_count(4)
        expect(remix.locator(".select__menu")).to_have_count(0)
        remix.locator("input[name=q_sponsorship][value=No]").check()
        remix.locator("#submit_app").click()
        expect(remix.get_by_text("Thank you for applying!")).to_be_visible()
        sub = httpx.get(f"{ATS}/api/submissions").json()[-1]
        assert sub["fields"]["q_work_auth"] == "Yes", sub

        # A page that hydrates late (server-rendered React): it swaps the form for an empty
        # copy after load and again after the first fill, and drops the panel each time.
        hyd = ctx.new_page()
        hyd.goto(f"{ATS}/acme-robotics/jobs/hydrate-{int(time.time())}")
        hpanel = hyd.locator("#job-hunter-panel")
        expect(hpanel.get_by_text("Review the page, then submit it yourself")).to_be_visible(
            timeout=60000)
        expect(hyd.locator("body[data-hydrated='2']")).to_be_attached(timeout=20000)
        expect(hpanel.get_by_text("The page reloaded the form")).to_be_visible(timeout=10000)
        expect(hyd.locator("#first_name")).to_have_value("Jane", timeout=10000)
        expect(hyd.locator("#email")).not_to_have_value("")
        expect(hyd.locator("#q_work_auth")).to_have_value("Yes")
        expect(hyd.locator("input[name=q_sponsorship]:checked")).to_have_count(0)  # for the user
        expect(hyd.locator("input[name=consent_future]")).to_be_checked()
        n_files = hyd.evaluate("""() => ['resume', 'cover_letter'].map(
            n => document.querySelector(`[name=${n}]`).files.length)""")
        assert n_files == [1, 1], n_files
        shot(hyd, shots, "07-restored-after-hydration")
        hyd.locator("input[name=q_sponsorship][value=No]").check()
        hyd.locator("#submit_app").click()
        expect(hyd.get_by_text("Thank you for applying!")).to_be_visible()
        sub = httpx.get(f"{ATS}/api/submissions").json()[-1]
        assert sub["fields"]["first_name"] == "Jane" and sub["files"], sub

        # Any website: a company career site no ATS adapter knows, with a three-step
        # application. Step 1 has no <form>; "Next" swaps in questions on the same address;
        # "Continue" opens a second page. Every step fills on its own, for the same job.
        port = ATS.rsplit(":", 1)[-1]
        slug = f"sdet-{int(time.time())}"
        car = ctx.new_page()
        car.goto(f"http://careers.northwind.test:{port}/careers/positions/{slug}")
        cpanel = car.locator("#job-hunter-panel")
        expect(cpanel.get_by_text("Review the page, then submit it yourself")).to_be_visible(
            timeout=60000)
        expect(car.locator("#fullName")).to_have_value("Jane Tester")
        expect(car.locator("#mail")).to_have_value(email)
        expect(car.locator("#mobile")).to_have_value("+1 555 0100")
        assert car.evaluate("() => document.getElementById('cv').files.length") == 1
        expect(car.get_by_role("searchbox")).to_have_value("")  # the site search is left alone
        shot(car, shots, "08-any-site-step-1")
        car.locator("#next").click()  # the user moves on; the extension never clicks Next

        expect(car.locator("#auth")).to_have_value("Yes", timeout=30000)
        expect(car.locator("#pay")).to_have_value("Open to discussion")
        expect(car.locator("#why")).not_to_have_value("")
        expect(car.locator("input[name=sponsor]:checked")).to_have_count(0)  # for the user
        shot(car, shots, "09-any-site-step-2")
        car.get_by_role("radio", name="No").check()
        car.locator("#continue").click()

        expect(car).to_have_url(re.compile(r"/review$"))
        expect(car.locator("#gender")).to_have_value("Male", timeout=30000)
        expect(car.locator("#veteran")).to_have_value("I am not a protected veteran")
        expect(car.locator("input[name=terms]")).not_to_be_checked()  # no saved answer
        shot(car, shots, "10-any-site-step-3")
        before = len(httpx.get(f"{ATS}/api/submissions").json())
        time.sleep(1)
        assert len(httpx.get(f"{ATS}/api/submissions").json()) == before  # nothing submitted
        car.locator("input[name=terms]").check()
        car.locator("#submit_app").click()
        expect(car.get_by_text("Thank you for applying!")).to_be_visible()
        sub = httpx.get(f"{ATS}/api/submissions").json()[-1]
        assert sub["job"] == f"careers/{slug}" and sub["fields"]["gender"] == "Male", sub
        # Recorded once, for the job of step 1 (step 3 reused it rather than reading
        # "Almost done" as a new job).
        deadline = time.time() + 10
        mine: list = []
        while time.time() < deadline and not mine:
            mine = [a for a in httpx.get(f"{API}/api/v1/applications", headers=headers).json()
                    if a.get("company") and "northwind" in a["company"].lower()]
            time.sleep(0.5)
        assert len(mine) == 1 and mine[0]["job_title"] == "Senior SDET", mine
        assert mine[0]["status"] == "applied", mine

        # A job posting without a form: nothing is sent until the user asks for their match.
        def jobs() -> list:
            return httpx.get(f"{API}/api/v1/jobs?limit=200", headers=headers).json()

        n_jobs = len(jobs())
        ref = f"fit-{int(time.time())}"
        post = ctx.new_page()
        post.goto(f"{ATS}/globex/postings/{ref}")
        mpanel = post.locator("#job-hunter-panel")
        expect(mpanel.get_by_role("button", name="Check my match")).to_be_visible()
        assert len(jobs()) == n_jobs
        mpanel.get_by_role("button", name="Check my match").click()
        expect(mpanel.get_by_text(re.compile(r"^\d+%$"))).to_be_visible()
        expect(mpanel.get_by_role("button", name="+ Kafka")).to_be_visible()
        shot(post, shots, "11-match-card")
        before_score = mpanel.locator(".score").inner_text()
        mpanel.get_by_role("button", name="+ Kubernetes").click()
        mpanel.get_by_role("button", name="Yes, I have it").click()
        expect(mpanel.get_by_role("button", name="+ Kubernetes")).to_have_count(0)
        assert int(mpanel.locator(".score").inner_text()[:-1]) > int(before_score[:-1])
        mpanel.get_by_role("button", name="Save job").click()
        expect(mpanel.get_by_text("Saved", exact=True)).to_be_visible()
        saved = httpx.get(f"{API}/api/v1/jobs?state=shortlisted", headers=headers).json()
        assert [j["company"] for j in saved] == ["Globex"], saved

        # A questionnaire: answer what is left in the panel, once.
        q = ctx.new_page()
        q.goto(f"{ATS}/globex/jobs/custom-{ref}")
        qpanel = q.locator("#job-hunter-panel")
        expect(qpanel.get_by_text("Needs you (2)")).to_be_visible(timeout=60000)
        shot(q, shots, "12-answer-in-panel")
        qpanel.get_by_role("combobox", name=re.compile("sponsorship")).select_option("No")
        # Typing on the page itself is offered for remembering too.
        q.locator("#q_custom").fill("I replayed recorded topics against a test broker.")
        q.locator("#q_custom").blur()
        qpanel.get_by_role("button", name="Fill and remember (2)").click()
        expect(qpanel.get_by_text("All questions answered")).to_be_visible()
        expect(q.locator("input[name=q_sponsorship][value=No]")).to_be_checked()
        shot(q, shots, "13-remembered")

        # The next employer's form asks the same and needs nothing from the user.
        q.goto(f"{ATS}/initech/jobs/custom-{ref}")
        expect(qpanel.get_by_text("Review the page, then submit it yourself")).to_be_visible(
            timeout=60000)
        expect(q.locator("input[name=q_sponsorship][value=No]")).to_be_checked()
        expect(q.locator("#q_custom")).to_have_value(
            "I replayed recorded topics against a test broker.")
        expect(qpanel.get_by_text("Needs you")).to_have_count(0)
        assert q.evaluate("() => document.querySelector('#resume').files.length") == 1
        shot(q, shots, "14-next-form-complete")

        # Workable markup, as on a real form: the resume drop zone's label is an icon with
        # SVG fallback text, and yes/no questions are radio groups named by aria-labelledby.
        # "Authorized ... without sponsorship?" takes both saved answers.
        r = httpx.put(f"{API}/api/v1/profile/answers", headers=headers, json={
            "question_key": "requires_sponsorship",
            "question_text": "Will you now or in the future need visa sponsorship?",
            "answer": "No"})
        assert r.status_code == 200, r.text
        wk = ctx.new_page()
        wk.goto(f"{ATS}/workable/skylight-frame/j/W{int(time.time())}/apply/")
        wpanel = wk.locator("#job-hunter-panel")
        expect(wpanel.get_by_text("Review the page, then submit it yourself")).to_be_visible(
            timeout=60000)
        expect(wk.locator("#firstname")).to_have_value("Jane")
        assert wk.evaluate("() => document.getElementById('input_files_input').files.length") == 1
        expect(wpanel.get_by_text("Unrecognized file upload")).to_have_count(0)
        expect(wk.locator("input[name=QA_12768168][value=true]")).to_be_checked()
        expect(wk.locator("[data-ui=QA_12768168] [role=radio][aria-checked=true]")).to_have_text(
            "YES")
        expect(wk.locator("input[name=QA_12768169][value=false]")).to_be_checked()
        expect(wk.locator("#cover_letter")).not_to_have_value("")
        # A written question, drafted from the verified resume and marked to check.
        essay = wk.locator("#QA_essay")
        expect(essay).to_have_value(re.compile(r"Built a Playwright framework that cut "
                                               r"regression time by 35%"))
        expect(essay).to_have_attribute("data-jh-draft", "1")
        expect(wpanel.get_by_text(re.compile(r"Drafted answers: check before you submit"))
               ).to_be_visible()
        shot(wk, shots, "15-workable")
        wk.locator("[data-ui=apply-button]").click()
        expect(wk.get_by_text("Thank you for applying!")).to_be_visible()
        sub = httpx.get(f"{ATS}/api/submissions").json()[-1]
        assert sub["fields"]["QA_12768168"] == "true", sub
        assert sub["fields"]["QA_12768169"] == "false", sub
        assert sub["files"].get("resume", "").endswith(".docx"), sub
        assert "Playwright framework" in sub["fields"]["QA_essay"], sub

        # A site that refuses the submission ("access the application from a different
        # browser"): nothing is recorded as applied, and the panel says what happened.
        def applied_count() -> int:
            return sum(1 for a in httpx.get(f"{API}/api/v1/applications", headers=headers).json()
                       if a["status"] == "applied")

        # The Workable submit is recorded once its confirmation page has loaded.
        deadline = time.time() + 20
        while time.time() < deadline and not any(
                a["status"] == "applied" and (a.get("company") or "") == "Skylight Frame"
                for a in httpx.get(f"{API}/api/v1/applications", headers=headers).json()):
            time.sleep(0.5)
        assert any(a["status"] == "applied" and (a.get("company") or "") == "Skylight Frame"
                   for a in httpx.get(f"{API}/api/v1/applications", headers=headers).json())
        before_applied = applied_count()
        rf = ctx.new_page()
        rf.goto(f"{ATS}/acme-robotics/jobs/refuse-{int(time.time())}")
        rpanel2 = rf.locator("#job-hunter-panel")
        expect(rpanel2.get_by_text("Review the page, then submit it yourself")).to_be_visible(
            timeout=60000)
        rf.get_by_label("No").last.check()
        rf.locator("#submit_app").click()
        expect(rf.get_by_text("different browser")).to_be_visible()
        expect(rf.locator("#job-hunter-panel").get_by_text("did not accept the application")
               ).to_be_visible(timeout=20000)
        time.sleep(7)
        assert applied_count() == before_applied
        assert not any(s["job"].startswith("acme-robotics/refuse-")
                       for s in httpx.get(f"{ATS}/api/submissions").json())
        shot(rf, shots, "12-refused-not-recorded")
        ctx.close()
    print("extension e2e: OK")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", type=Path)
    a = ap.parse_args()
    if a.shots:
        a.shots.mkdir(parents=True, exist_ok=True)
    run(a.shots)
