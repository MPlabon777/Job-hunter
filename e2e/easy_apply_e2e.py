"""Easy apply on a phone-sized screen, against a running stack (mock jobs, mock employer site).

    BASE_URL=http://localhost:3000 python e2e/easy_apply_e2e.py [--shots DIR]

Sets up a fresh user, then does what a person does on their phone: turn applying on, pick
jobs, tap Apply, answer what the forms ask, check one application, send it, skip another.
"""

import argparse
import os
import sys
import time
from pathlib import Path

import httpx
from playwright.sync_api import Page, expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from tests.fixtures.resumes import SAMPLE_TEXT_RESUME  # noqa: E402

BASE = os.environ.get("BASE_URL", "http://localhost:3000")
PASSWORD = "correct horse battery staple"
SLOW = 90_000  # tailoring and filling a real form in a browser takes a while


def prepare_user(email: str) -> None:
    """Sign-up, resume and search have their own test (dashboard_smoke.py): use the API."""
    with httpx.Client(base_url=f"{BASE}/api/v1", timeout=60) as c:
        c.post("/auth/register", json={"email": email, "password": PASSWORD}).raise_for_status()
        token = c.post("/auth/login", json={"email": email, "password": PASSWORD}).json()
        c.headers["Authorization"] = f"Bearer {token['access_token']}"
        c.put("/preferences", json={"target_titles": ["SDET", "QA Automation Engineer"],
                                    "min_match_score": 40}).raise_for_status()
        resume = c.post("/resumes", files={
            "file": ("resume.txt", SAMPLE_TEXT_RESUME.encode(), "text/plain")}).json()
        c.post(f"/resumes/{resume['id']}/parse").raise_for_status()
        c.post("/profile/facts/verify-all").raise_for_status()
        c.post("/searches").raise_for_status()
        for _ in range(60):  # the search runs in the background when there is a worker
            if c.get("/easy-apply").json()["matches"]:
                return
            time.sleep(1)
    raise AssertionError("the search found no matches")


def run(shots: Path | None) -> None:
    email = f"easy-{int(time.time())}@example.com"
    prepare_user(email)

    def shot(page: Page, name: str, full: bool = False) -> None:
        if shots:
            page.screenshot(path=str(shots / f"{name}.png"), full_page=full)

    def no_sideways_scroll(page: Page) -> None:
        wide = page.evaluate("document.documentElement.scrollWidth - innerWidth")
        assert wide <= 0, f"the page is {wide}px wider than the phone"

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROME_PATH") or None)
        page = browser.new_context(**p.devices["iPhone 13"]).new_page()
        page.set_default_timeout(20_000)
        page.goto(f"{BASE}/login")
        page.get_by_label("Email").fill(email)
        page.get_by_label("Password").fill(PASSWORD)
        page.get_by_role("button", name="Sign in").click()
        expect(page.get_by_role("heading", name="Jobs for you")).to_be_visible()
        expect(page.locator(".feed-card").first).to_be_visible()
        no_sideways_scroll(page)
        page.get_by_label("Select Senior SDET at Northwind Payments").check()
        page.get_by_label("Select SDET - AI Evaluation at Litware AI").check()
        shot(page, "01-pick-jobs")
        page.get_by_role("button", name="Apply to 2 jobs").click()
        # Applying is off for a new account: the app says so at that moment, not before.
        page.get_by_role("button", name="Turn on and apply").click()
        expect(page.get_by_text("You check each application")).to_be_visible()
        expect(page.get_by_text("Applying to 2 jobs.")).to_be_visible()
        no_sideways_scroll(page)
        page.get_by_role("link", name="Follow it in Applications").click()
        expect(page.get_by_role("heading", name="Applying (")).to_be_visible()
        shot(page, "02-applying")

        # Both forms ask the same two things; each is answered once.
        expect(page.get_by_role("heading", name="Questions for you (2)")).to_be_visible(
            timeout=SLOW)
        expect(page.get_by_role("heading", name="Applying (")).to_have_count(0, timeout=SLOW)
        shot(page, "03-questions")
        page.locator("form", has_text="authorized to work").get_by_label("Yes", exact=True).check()
        page.locator("form", has_text="authorized to work").get_by_role("button").click()
        expect(page.get_by_role("heading", name="Questions for you (1)")).to_be_visible()
        page.locator("form", has_text="sponsorship").get_by_label("No", exact=True).check()
        page.locator("form", has_text="sponsorship").get_by_role("button").click()
        expect(page.get_by_role("heading", name="Ready for you to check (2)")).to_be_visible(
            timeout=SLOW)
        no_sideways_scroll(page)
        shot(page, "04-ready-to-check")

        page.get_by_role("link", name="Check and send").first.click()
        expect(page.get_by_text("Nothing has been submitted yet.")).to_be_visible()
        expect(page.get_by_role("cell", name="Your saved answer").first).to_be_visible()
        no_sideways_scroll(page)
        shot(page, "05-check-answers")
        page.get_by_role("tab", name="Resume").click()
        expect(page.locator(".paper-name")).to_have_text("Jane Q Tester")
        no_sideways_scroll(page)
        shot(page, "06-check-resume")
        page.get_by_role("tab", name="Cover letter").click()
        expect(page.locator(".letter")).to_be_visible()
        first = page.url
        # Pausing stops Send, and the reason is where the thumb is.
        page.get_by_role("button", name="Pause all automation").click()
        expect(page.get_by_text("Everything is paused")).to_be_visible()
        page.get_by_role("button", name="Send application").click()
        blocked = page.locator(".easy-bar").get_by_role("alert")
        expect(blocked).to_be_in_viewport()
        page.locator(".easy-bar").get_by_role("button", name="Resume automation").click()
        expect(blocked).to_have_count(0)
        page.get_by_role("button", name="Send application").click()

        # Straight on to the next one, which this person skips.
        page.wait_for_url(lambda u: "/apply/" in u and u != first)
        page.get_by_role("button", name="Skip job").click()
        expect(page.get_by_role("heading", name="Applications")).to_be_visible()
        expect(page.get_by_role("heading", name="Sent in the last 24 hours (1)")).to_be_visible(
            timeout=SLOW)
        expect(page.get_by_role("heading", name="Ready for you to check")).to_have_count(0)
        shot(page, "07-sent", full=True)

        # A single job, opened on its own page.
        page.goto(f"{BASE}/apply")  # the old address still leads to the list
        page.locator(".feed-link").nth(3).scroll_into_view_if_needed()
        before = page.evaluate("scrollY")
        assert before > 100
        page.locator(".feed-link").nth(3).click()
        expect(page.get_by_role("article", name="Job details")).to_be_visible()
        page.go_back()  # lands where the list was left
        expect(page.locator(".feed-card").first).to_be_visible()
        page.wait_for_function("y => Math.abs(scrollY - y) < 150", arg=before)
        page.locator(".feed-link").first.click()
        expect(page.get_by_role("article", name="Job details")).to_be_visible()
        expect(page.get_by_role("button", name="Apply", exact=True)).to_be_visible()
        no_sideways_scroll(page)
        shot(page, "08-one-job")

        # Strict rules never empty the page: the jobs stay, with the reason.
        desk = browser.new_page(viewport={"width": 1360, "height": 900})
        desk.set_default_timeout(20_000)
        desk.goto(f"{BASE}/login")
        desk.get_by_label("Email").fill(email)
        desk.get_by_label("Password").fill(PASSWORD)
        desk.get_by_role("button", name="Sign in").click()
        expect(desk.get_by_role("article", name="Job details")).to_be_visible()
        shot(desk, "09-desktop")
        with httpx.Client(base_url=f"{BASE}/api/v1", timeout=60) as c:
            token = c.post("/auth/login", json={"email": email, "password": PASSWORD}).json()
            c.put("/preferences", json={"min_match_score": 100}, headers={
                "Authorization": f"Bearer {token['access_token']}"}).raise_for_status()
        desk.reload()
        expect(desk.get_by_role("heading", name="Inside your rules (0)")).to_be_visible()
        cards = desk.locator(".feed-card")
        expect(cards.first).to_contain_text("your minimum is 100")
        cards.nth(1).get_by_role("link").click()  # opens beside the list
        title = cards.nth(1).locator(".job-title").inner_text()
        expect(desk.locator(".panel-title")).to_have_text(title)
        expect(desk.get_by_text("Outside your rules, so the autopilot")).to_be_visible()
        shot(desk, "10-outside-rules")
        desk.get_by_label("Search these jobs").fill("zzz")
        expect(desk.get_by_text("No jobs match these filters")).to_be_visible()
        desk.get_by_role("button", name="Clear filters").click()
        expect(cards.first).to_be_visible()

        # A job hidden by mistake comes back.
        desk.goto(BASE)
        desk.locator(".feed-link").first.click()
        title = desk.locator(".panel-title").inner_text()
        desk.get_by_role("button", name="Not interested").click()
        expect(desk.get_by_text(f"{title} is hidden.")).to_be_visible()
        desk.get_by_role("button", name="Undo").click()
        expect(desk.locator(".feed-card", has_text=title).first).to_be_visible()

        # A new account: a job title is enough to see jobs.
        fresh = browser.new_context(**p.devices["iPhone 13"]).new_page()
        fresh.set_default_timeout(20_000)
        fresh.goto(f"{BASE}/register")
        fresh.get_by_label("Email").fill(f"first-{int(time.time())}@example.com")
        fresh.get_by_label("Password").fill(PASSWORD)
        fresh.get_by_role("button", name="Create account").click()
        fresh.get_by_label("Job title").fill("SDET, QA Engineer")
        shot(fresh, "11-first-visit")
        fresh.get_by_role("button", name="Show me jobs").click()
        expect(fresh.locator(".feed-card").first).to_be_visible(timeout=SLOW)
        fresh.goto(f"{BASE}/profile")
        expect(fresh.get_by_text("No resume uploaded")).to_be_visible()
        no_sideways_scroll(fresh)
        fresh.goto(BASE)
        fresh.locator(".feed-link").first.click()
        fresh.get_by_role("button", name="Apply", exact=True).click()
        expect(fresh.get_by_text("Add your resume first")).to_be_visible()
        no_sideways_scroll(fresh)
        browser.close()
    print("easy apply test passed")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", type=Path)
    args = ap.parse_args()
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
    run(args.shots)
