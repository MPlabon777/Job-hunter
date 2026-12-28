"""The career tools in a browser, against a running stack (mock jobs, no LLM).

    BASE_URL=http://localhost:3000 python e2e/career_tools_e2e.py [--shots DIR]

One person builds a resume from nothing on a phone. Another likes and filters jobs, picks a
letter tone, downloads PDFs, books an interview, prepares for it and looks up pay.
"""

import argparse
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from playwright.sync_api import Page, expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from easy_apply_e2e import BASE, PASSWORD, prepare_user  # noqa: E402


def sign_in(page: Page, email: str) -> None:
    page.set_default_timeout(20_000)
    page.goto(f"{BASE}/login")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("heading", name="Jobs for you")).to_be_visible()


def fits(page: Page) -> None:
    wide = page.evaluate("document.documentElement.scrollWidth - innerWidth")
    assert wide <= 0, f"{page.url} is {wide}px wider than the screen"


def apply_by_hand(email: str) -> None:
    """One application the user sent themselves, so that there is something to interview for."""
    with httpx.Client(base_url=f"{BASE}/api/v1", timeout=90) as c:
        token = c.post("/auth/login", json={"email": email, "password": PASSWORD}).json()
        c.headers["Authorization"] = f"Bearer {token['access_token']}"
        job = next(j for j in c.get("/jobs").json() if j["title"] == "Senior SDET")
        c.post(f"/jobs/{job['id']}/applications", json={"use_llm": False}).raise_for_status()
        for _ in range(60):  # prepared in the background when there is a worker
            app = next(iter(c.get("/applications").json()), None)
            if app and app["status"] == "pending_approval":
                break
            time.sleep(1)
        assert app
        c.patch(f"/applications/{app['id']}/status", json={"status": "applied"}).raise_for_status()


def run(shots: Path | None) -> None:
    stamp = int(time.time())

    def shot(page: Page, name: str) -> None:
        if shots:
            page.screenshot(path=str(shots / f"{name}.png"), full_page=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROME_PATH") or None)

        # A resume from nothing, on a phone.
        new = f"new-{stamp}@example.com"
        httpx.post(f"{BASE}/api/v1/auth/register",
                   json={"email": new, "password": PASSWORD}).raise_for_status()
        phone = browser.new_context(**p.devices["iPhone 13"]).new_page()
        sign_in(phone, new)
        phone.goto(f"{BASE}/profile/build")
        expect(phone.get_by_role("button", name="Make my resume")).to_be_disabled()
        phone.get_by_label("First name").fill("Sam")
        phone.get_by_label("Last name").fill("Rivera")
        phone.get_by_role("button", name="Save details").click()
        expect(phone.get_by_text("Saved", exact=True)).to_be_visible()
        phone.get_by_label("Job title").fill("QA Engineer")
        phone.get_by_label("Company").fill("Acme")
        phone.get_by_label("Started").fill("2022-03")
        phone.get_by_label("I work here now").check()
        phone.get_by_label("What you did").fill("Automated API tests\n- Cut release checks by 2 days")
        phone.get_by_role("button", name="Add this job").click()
        expect(phone.get_by_text("QA Engineer at Acme")).to_be_visible()
        phone.get_by_label("Skills you have used").fill("Python, Playwright")
        phone.get_by_role("button", name="Add skills").click()
        expect(phone.get_by_text("Skills: Python, Playwright")).to_be_visible()
        fits(phone)
        shot(phone, "01-build-resume")
        phone.get_by_role("button", name="Make my resume").click()
        expect(phone.get_by_text("Your resume is ready")).to_be_visible()
        phone.goto(f"{BASE}/profile")
        expect(phone.get_by_role("heading", name="Resume score")).to_be_visible()
        fits(phone)
        phone.context.close()

        # The rest, for someone with jobs and one sent application.
        email = f"career-{stamp}@example.com"
        prepare_user(email)
        apply_by_hand(email)
        page = browser.new_page(viewport={"width": 1360, "height": 900})
        sign_in(page, email)

        page.goto(f"{BASE}/profile")
        expect(page.get_by_role("heading", name="Resume score")).to_be_visible()
        shot(page, "02-resume-score")

        page.goto(BASE)
        page.get_by_label("Search these jobs").fill("engineer")
        page.get_by_role("button", name="Like").click()
        expect(page.get_by_role("button", name="Like")).to_have_text("♥ Liked")
        expect(page.locator(".feed-current")).to_contain_text("♥ Liked")
        shot(page, "03-job-filters")
        page.reload()  # the filters are still there next time
        expect(page.get_by_label("Search these jobs")).to_have_value("engineer")
        page.get_by_role("button", name="Clear filters").click()
        expect(page.get_by_label("Search these jobs")).to_have_value("")

        page.goto(f"{BASE}/preferences")
        page.get_by_label("Tone").select_option("informal")
        page.get_by_role("button", name="Save preferences").click()
        expect(page.get_by_text("Saved.")).to_be_visible()
        page.goto(f"{BASE}/applications")
        page.get_by_role("link", name="Senior SDET").first.click()
        page.get_by_role("link", name="View job").click()
        page.get_by_text("More about this job").click()
        page.get_by_role("button", name="New cover letter").click()
        expect(page.locator(".letter")).to_contain_text("Hi Northwind Payments Hiring Team")
        for button, suffix in (("Download PDF", ".pdf"), ("Word", ".docx")):
            with page.expect_download() as dl:
                page.get_by_role("button", name=button).last.click()
            assert dl.value.suggested_filename == f"cover-letter{suffix}"

        page.goto(f"{BASE}/interviews")
        page.get_by_role("button", name="Add interview").click()
        page.get_by_label(re.compile("^Job")).select_option(index=1)
        soon = datetime.now() + timedelta(hours=20)
        page.get_by_label("Date and time").fill(soon.strftime("%Y-%m-%dT%H:%M"))
        page.get_by_label("Link, address").fill("https://meet.example/abc")
        page.get_by_label("Notes").fill("With the QA lead")
        page.get_by_role("button", name="Save interview").click()
        expect(page.locator(".week-item")).to_contain_text("Senior SDET")
        expect(page.get_by_role("link", name="Join the call")).to_be_visible()
        with page.expect_download() as dl:
            page.get_by_role("button", name="Add to my calendar").click()
        assert dl.value.suggested_filename == "interview.ics"
        shot(page, "04-interviews")

        page.get_by_role("link", name="Prepare", exact=True).click()
        page.get_by_role("button", name="Prepare me").click()
        page.get_by_text("Tell me about a time you used Playwright.").click()
        question = page.locator("details[open]")
        expect(question.get_by_text("cut regression time by 35%")).to_be_visible()
        question.get_by_label("Practice your answer").fill("We tested stuff.")
        question.get_by_role("button", name="Get feedback").click()
        expect(question.get_by_text("Better next time")).to_be_visible()
        shot(page, "05-interview-prep")

        page.goto(f"{BASE}/salaries")
        page.get_by_label("Pay", exact=True).fill("50")
        expect(page.locator("[data-period=year]")).to_have_text("$104,000")
        page.get_by_label("Mon start").fill("09:00")
        page.get_by_label("Mon end").fill("17:30")
        expect(page.get_by_text("for 8.50 hours")).to_be_visible()
        shot(page, "06-pay")

        page.goto(f"{BASE}/companies")
        page.get_by_label("Search companies").fill("northwind")
        page.get_by_role("link", name="See jobs").click()
        expect(page.get_by_text("Only jobs at Northwind Payments.")).to_be_visible()

        # Every new page fits a phone.
        state = page.context.storage_state()
        small = browser.new_context(**p.devices["iPhone 13"], storage_state=state).new_page()
        for path, heading in (("/interviews", "Interviews"), ("/salaries", "Pay & calculators"),
                              ("/companies", "Companies"), ("/", "Jobs for you"),
                              ("/applications", "Applications"), ("/profile", "Profile & resume")):
            small.goto(f"{BASE}{path}")
            expect(small.get_by_role("heading", name=heading, exact=True)).to_be_visible()
            small.wait_for_load_state("networkidle")
            fits(small)
            shot(small, "phone-" + (path.strip("/") or "jobs"))
        browser.close()
    print("career tools test passed")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", type=Path)
    args = ap.parse_args()
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
    run(args.shots)
