"""Reading the site's answer to a submit click, in a real browser.

Only what is new since the click counts. Text that was already on the page (a job description
that says "thank you for your interest") must never mark an application as applied, and a
hidden error template must never mark a sent application as failed: FAILED invites a retry,
which would be a second application to the employer.
"""

from app.automation.adapters.bamboohr import BambooHRAdapter
from app.automation.adapters.jobvite import JobviteAdapter
from app.automation.adapters.workable import WorkableAdapter
from app.automation.browser import chromium_page

FORM = """<h1>QA Engineer at Acme</h1>
<p>Thank you for your interest in Acme. Once your application has been submitted, our
team reviews it within a week.</p>
<span class="error" style="display:none">This field is required</span>
<div role="alert"></div>
<form><input name="email"><button type="submit">Submit application</button></form>"""


async def test_text_already_on_the_page_is_not_a_confirmation() -> None:
    async with chromium_page() as page:
        await page.set_content(FORM)
        for adapter in (BambooHRAdapter(), JobviteAdapter(), WorkableAdapter()):
            adapter.confirmation_wait_ms = 500  # type: ignore[misc]
            before = await adapter.snapshot(page)
            result = await adapter.read_confirmation(page, before)
            assert not result.confirmed, adapter.name
            assert not result.rejected, adapter.name  # hidden template, empty live region


async def test_late_confirmation_after_a_transient_alert_is_read() -> None:
    adapter = WorkableAdapter()
    async with chromium_page() as page:
        await page.set_content(FORM)
        before = await adapter.snapshot(page)
        await page.evaluate("""() => {
          document.querySelector('[role=alert]').textContent = 'Submitting...';
          setTimeout(() => {
            document.querySelector('[role=alert]').textContent = '';
            document.body.insertAdjacentHTML('beforeend', '<h2>Thank you for applying!</h2>');
          }, 700);
        }""")
        result = await adapter.read_confirmation(page, before)
        assert result.confirmed and not result.rejected


async def test_a_new_visible_error_is_a_rejection() -> None:
    adapter = WorkableAdapter()
    async with chromium_page() as page:
        await page.set_content(FORM)
        before = await adapter.snapshot(page)
        await page.evaluate("""() => { document.querySelector('[role=alert]').textContent =
                                       'Missing: email'; }""")
        result = await adapter.read_confirmation(page, before)
        assert not result.confirmed and result.rejected and result.error == "Missing: email"


async def test_social_apply_buttons_are_never_the_submit_button() -> None:
    async with chromium_page() as page:
        await page.set_content("""<form>
          <button type="submit">Apply with LinkedIn</button>
          <button type="submit">Apply with Indeed</button>
          <input name="email">
          <button type="submit" id="real">Send Application</button></form>""")
        for adapter in (JobviteAdapter(), BambooHRAdapter()):
            button = (await adapter.form(page)).locator(adapter.submit_selector).first
            assert await button.get_attribute("id") == "real", adapter.name
