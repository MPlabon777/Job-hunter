"""Ashby-hosted application forms (jobs.ashbyhq.com/<company>/<id>/application).

Structure read from a live Ashby form (December 2026): a React page with no <form>. Each
question is a div.ashby-application-form-field-entry whose data-field-path is the field's
key and whose label.ashby-application-form-question-title is the question. Yes/no questions
are two buttons (data-option="yes"/"no") over a hidden checkbox; location is an autocomplete
combobox; the submit button is .ashby-application-form-submit-button. Ashby loads an
invisible reCAPTCHA Enterprise, which is score-based and asks nothing; a visible challenge
stops the agent.
"""

import re
from typing import ClassVar

from playwright.async_api import Locator, Page

from app.automation.adapters.base import LabelDrivenAdapter, host_matches, mock_family_match
from app.automation.fields import FormField, css_string
from app.automation.mapping import FilledField

HOSTS = ("jobs.ashbyhq.com",)

EXTRACT_ASHBY_JS = r"""
() => {
  const text = (el) => (el ? el.textContent.replace(/\s+/g, ' ').replace(/\*/g, '').trim() : '');
  const out = [];
  for (const entry of document.querySelectorAll('.ashby-application-form-field-entry')) {
    const key = entry.getAttribute('data-field-path');
    if (!key) continue;
    const title = entry.querySelector('.ashby-application-form-question-title');
    const label = text(title) || key;
    const required = !!(title && /required/.test(title.className))
      || !!entry.querySelector('[required], [aria-required=true]');
    const yesno = entry.querySelector('.ashby-application-form-input-yesno');
    if (yesno) {
      out.push({name: key, label, kind: 'radio', required, options: ['Yes', 'No'], accept: null});
      continue;
    }
    const file = entry.querySelector('input[type=file]');
    if (file) {
      out.push({name: key, label, kind: 'file', required, options: [],
                accept: file.getAttribute('accept')});
      continue;
    }
    const radios = [...entry.querySelectorAll('input[type=radio], input[type=checkbox]')];
    if (radios.length > 1 || (radios.length === 1 && radios[0].type === 'radio')) {
      const opts = radios.map((r) => text(entry.querySelector(`label[for="${CSS.escape(r.id)}"]`))
        || r.value);
      out.push({name: key, label, kind: 'radio', required, options: opts, accept: null});
      continue;
    }
    if (radios.length === 1) {
      out.push({name: key, label, kind: 'checkbox', required, options: [], accept: null});
      continue;
    }
    const sel = entry.querySelector('select');
    if (sel) {
      out.push({name: key, label, kind: 'select', required,
        options: [...sel.options].filter((o) => o.value).map((o) => o.textContent.trim()),
        accept: null});
      continue;
    }
    const area = entry.querySelector('textarea');
    if (area) { out.push({name: key, label, kind: 'textarea', required, options: [], accept: null});
      continue; }
    const input = entry.querySelector('input');
    if (input) {
      const t = (input.type || 'text').toLowerCase();
      out.push({name: key, label, kind: ['email', 'tel', 'url', 'number', 'date'].includes(t)
        ? t : 'text', required, options: [], accept: null});
    }
  }
  return out;
}
"""


class AshbyAdapter(LabelDrivenAdapter):
    name: ClassVar[str] = "ashby"
    form_selector: ClassVar[str] = "body"
    submit_selector: ClassVar[str] = ".ashby-application-form-submit-button, button[type=submit]"
    submit_request: ClassVar[re.Pattern[str] | None] = re.compile(
        r"SubmitSingleApplicationForm|/application/submit|/apply$", re.I)
    confirmation_text: ClassVar[re.Pattern[str]] = re.compile(
        r"thank(s| you) for applying|application (was )?(successfully )?(submitted|received)",
        re.I)

    def matches(self, url: str) -> bool:
        return host_matches(url, HOSTS) or mock_family_match(url, self.name)

    async def has_form(self, page: Page) -> bool:
        try:
            await page.locator(".ashby-application-form-field-entry").first.wait_for(
                timeout=8000)
        except Exception:  # noqa: BLE001 - no form rendered
            return False
        return True

    async def extract_fields(self, page: Page) -> list[FormField]:
        return [FormField.model_validate(r) for r in await page.evaluate(EXTRACT_ASHBY_JS)]

    def _entry(self, page: Page, key: str) -> Locator:
        return page.locator(".ashby-application-form-field-entry"
                            f'[data-field-path="{css_string(key)}"]')

    async def fill_custom(self, page: Page, f: FilledField) -> bool:
        entry = self._entry(page, f.name)
        if f.kind == "file":
            await entry.locator("input[type=file]").first.set_input_files(f.value)
            return True
        if f.kind == "radio" and await entry.locator(".ashby-application-form-input-yesno").count():
            choice = css_string(f.value.strip().lower())
            await entry.locator(f'[data-option="{choice}"]').first.click()
            return True
        if f.kind == "radio":
            option = entry.locator("label").filter(has_text=re.compile(
                rf"^\s*{re.escape(f.value)}\s*$"))
            await option.first.click()
            return True
        if f.kind == "checkbox":
            if f.value.lower() in ("yes", "true", "1"):
                await entry.locator("input[type=checkbox]").first.check(force=True)
            return True
        if f.kind == "select":
            await entry.locator("select").first.select_option(label=f.value)
            return True
        combo = entry.locator("input[role=combobox]")
        if await combo.count():
            await combo.first.fill(f.value)
            option = page.locator("[role=option]").first
            try:
                await option.wait_for(state="visible", timeout=2500)
                await option.click()
            except Exception:  # noqa: BLE001, S110 - no suggestion: the typed value stands
                pass
            return True
        control = entry.locator("textarea, input").first
        await control.fill(f.value)
        return True
