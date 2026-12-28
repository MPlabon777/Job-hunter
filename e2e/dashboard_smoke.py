"""Browser smoke test of the dashboard against a running stack (mock job source, no LLM).

    BASE_URL=http://localhost:3000 python e2e/dashboard_smoke.py [--shots DIR]

Registers a fresh user, uploads a synthetic resume, verifies facts, sets preferences, runs a
search, prepares an application and approves its documents, checking each page on the way.
Uses CHROME_PATH (or Playwright's bundled Chromium when unset).
"""

import argparse
import os
import re
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from tests.fixtures.resumes import SAMPLE_TEXT_RESUME  # noqa: E402

BASE = os.environ.get("BASE_URL", "http://localhost:3000")


def shot(page: Page, shots: Path | None, name: str) -> None:
    if shots:
        page.screenshot(path=str(shots / f"{name}.png"), full_page=True)


def job_url(page: Page, title: str) -> str:
    href = page.locator(".feed-link", has_text=title).first.get_attribute("href")
    return f"{BASE}{href}"


def run(shots: Path | None) -> None:
    email = f"smoke-{int(time.time())}@example.com"
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROME_PATH") or None)
        page = browser.new_page(viewport={"width": 1360, "height": 900})
        page.set_default_timeout(20000)

        page.goto(f"{BASE}/register")
        page.get_by_label("Email").fill(email)
        page.get_by_label("Password").fill("correct horse battery staple")
        page.get_by_role("button", name="Create account").click()
        expect(page.get_by_role("heading", name="Jobs for you")).to_be_visible()
        expect(page.get_by_role("link", name="Add my resume")).to_be_visible()
        expect(page.get_by_text("Applying is off")).to_be_visible()

        page.get_by_role("link", name="Job preferences").click()
        page.get_by_label("Target job titles").fill("SDET, QA Engineer")
        page.get_by_label("Minimum match score to prepare applications").fill("40")
        page.get_by_role("button", name="Save preferences").click()
        expect(page.get_by_text("Saved.")).to_be_visible()

        page.get_by_role("link", name="Profile & resume").click()
        resume = Path(tempfile.mkdtemp()) / "resume.txt"
        resume.write_text(SAMPLE_TEXT_RESUME)
        page.locator("input[type=file]").set_input_files(str(resume))
        expect(page.get_by_text("Review them below")).to_be_visible()
        expect(
            page.get_by_text("Built a Playwright framework that cut regression time by 35%.")
        ).to_be_visible()
        page.get_by_role("button", name="Verify all").click()
        expect(page.get_by_role("button", name="Verify all")).to_have_count(0)
        shot(page, shots, "profile")

        page.get_by_role("link", name="Jobs", exact=True).click()
        page.get_by_role("button", name="Find new jobs").click()
        expect(page.get_by_role("link", name="Senior SDET")).to_be_visible(timeout=60000)
        shot(page, shots, "jobs")

        job_page = job_url(page, "Senior SDET")
        page.goto(job_page)
        page.get_by_text("More about this job").click()
        expect(page.get_by_role("heading", name="Why this score")).to_be_visible()
        expect(page.get_by_text("Rule-based score.")).to_be_visible()
        page.get_by_role("button", name="Prepare application").click()
        expect(page.get_by_text("Materials are ready.")).to_be_visible(timeout=60000)
        expect(
            page.get_by_text("guard → filter → research → resume → cover_letter")
        ).to_be_visible()
        shot(page, shots, "job")

        page.get_by_role("link", name="Review and approve them").click()
        expect(page.get_by_role("heading", name="Your approval is needed")).to_be_visible()
        expect(page.locator(".paper-name")).to_have_text("Jane Q Tester")
        shot(page, shots, "application")
        page.get_by_role("button", name="Approve documents").click()
        expect(
            page.get_by_text("Research-only mode keeps it prepared without submitting.")
        ).to_be_visible()
        expect(page.get_by_role("heading", name="Your approval is needed")).to_have_count(0)

        page.get_by_role("button", name="More").click()  # stays open until the page reloads
        page.get_by_role("link", name="Agent activity").click()
        runs = page.locator(".table-click")  # the run list (the health table has agent names too)
        expect(runs.get_by_role("cell", name="Cover letter").first).to_be_visible()
        runs.get_by_role("cell", name="Filtering").first.click()
        expect(page.get_by_text("Scored", exact=False).first).to_be_visible()
        shot(page, shots, "activity")

        page.get_by_role("link", name="Notifications").click()
        expect(
            page.get_by_text("Review documents: Senior SDET at Northwind Payments")
        ).to_be_visible()
        page.get_by_role("link", name="Reports").click()
        expect(page.get_by_text("Match quality")).to_be_visible()
        shot(page, shots, "reports")

        page.get_by_role("link", name="Automation").click()
        page.get_by_role("button", name="Pause all automation now").click()
        expect(page.get_by_text("Everything is paused")).to_be_visible()
        page.get_by_role("button", name="Resume automation").first.click()
        expect(page.get_by_text("Applying is off")).to_be_visible()

        # Assisted submission to the mock ATS (needs it running at MOCK_ATS_BASE_URL).
        page.get_by_text("Assisted application").click()
        page.get_by_role("button", name="Save").click()
        expect(page.get_by_text("You check each application")).to_be_visible()
        # The answer profile: suggestions are pre-filled, two answers set, one save.
        page.get_by_role("link", name="Application answers").click()
        expect(page.get_by_role("heading", name="Application answers")).to_be_visible()
        expect(page.get_by_text("No application is waiting on a question")).to_be_visible()
        page.get_by_label("Are you legally authorized to work in the US?").select_option("Yes")
        page.get_by_label("Will you now or in the future need visa sponsorship").select_option(
            "No")
        page.get_by_role("button", name=re.compile(r"^Save \d+ answers?$")).click()
        expect(page.get_by_text("Saved.", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="All saved")).to_be_visible()
        shot(page, shots, "application-answers")
        page.goto(job_page)
        page.get_by_text("More about this job").click()
        page.get_by_role("button", name="Regenerate materials").click()
        page.get_by_role("link", name="Review and approve them").click(timeout=60000)
        page.get_by_role("button", name="Approve documents").click()
        expect(page.get_by_text("The form has been filled")).to_be_visible(timeout=60000)
        expect(page.get_by_role("cell", name="Your saved answer").first).to_be_visible()
        shot(page, shots, "submission-preview")
        page.get_by_role("button", name="Approve and submit").click()
        expect(page.get_by_text("Confirmation:")).to_be_visible(timeout=60000)
        shot(page, shots, "submitted")
        page.get_by_role("button", name="More").click()
        page.get_by_role("link", name="Automation", exact=True).click()
        expect(page.get_by_role("heading", name="Automation")).to_be_visible()
        page.get_by_label("Prepare applications for new top matches automatically").check()
        page.get_by_role("button", name="Save").click()
        expect(page.get_by_text("Saved", exact=True)).to_be_visible()

        page.reload()  # session survives a reload through the refresh cookie
        expect(page.get_by_role("heading", name="Automation")).to_be_visible()
        expect(page.get_by_label(
            "Prepare applications for new top matches automatically")).to_be_checked()

        page.get_by_role("link", name="Agent activity").click()
        expect(page.get_by_text("System health")).to_be_visible()
        expect(page.get_by_text("Database: ok")).to_be_visible()

        page.get_by_role("link", name="Profile & resume").click()
        with page.expect_download() as dl:
            page.get_by_role("button", name="Download my data").click()
        assert dl.value.suggested_filename == "job-hunter-export.json"
        shot(page, shots, "profile-account")

        page.get_by_role("button", name="Sign out").click()
        expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
        page.goto(f"{BASE}/jobs")
        expect(page.get_by_role("heading", name="Sign in")).to_be_visible()

        # Sign back in and delete the account.
        page.get_by_label("Email").fill(email)
        page.get_by_label("Password").fill("correct horse battery staple")
        page.get_by_role("button", name="Sign in").click()
        page.get_by_role("link", name="Profile & resume").click()
        page.get_by_role("button", name="Delete account…").click()
        page.get_by_label("Password", exact=True).fill("correct horse battery staple")
        page.get_by_label("Type DELETE to confirm").fill("DELETE")
        page.get_by_role("button", name="Delete my account").click()
        expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
        page.get_by_label("Email").fill(email)
        page.get_by_label("Password").fill("correct horse battery staple")
        page.get_by_role("button", name="Sign in").click()
        expect(page.get_by_text("Invalid email or password")).to_be_visible()
        browser.close()
    print("dashboard smoke test passed")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", type=Path)
    args = ap.parse_args()
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
    run(args.shots)
