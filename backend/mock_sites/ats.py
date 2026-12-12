"""A mock applicant tracking system for development and tests. Never a real employer.

    uvicorn mock_sites.ats:app --port 8100

Forms live at /{board}/jobs/{job_id}. The job id prefix picks a behaviour:

    captcha-*    the form carries a CAPTCHA (agents must stop and ask the user)
    login-*      the form requires signing in first
    error-*      submitting fails with a server error
    slow-*       submitting takes ~8 s (lets tests lose the response and verify later)
    custom-*     adds a required free-text question no saved answer covers
    remix-*      dropdowns are custom widgets like Greenhouse's new job boards (react-select
                 markup: an input with role=combobox, options rendered only when opened)
    closed-*     the posting is closed
    anything     a standard form with common screening and voluntary EEO questions

Submissions are kept in memory; GET /api/applications lets the status checker verify one.
"""

import asyncio
import html
import json
import secrets
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

app = FastAPI(title="Mock ATS", docs_url=None, redoc_url=None)
SUBMISSIONS: list[dict[str, Any]] = []

STYLE = """<style>body{font-family:sans-serif;max-width:720px;margin:2rem auto;padding:0 1rem}
label{display:block;margin:.8rem 0 .2rem}input,select,textarea{width:100%;padding:.4rem}
input[type=radio],input[type=checkbox]{width:auto;margin-right:.4rem}
fieldset{margin:1rem 0}.req{color:#b00}
.select__control{display:flex;border:1px solid #999;padding:.3rem;cursor:pointer}
.select__value-container{flex:1;display:flex;gap:.3rem}.select__input{border:0;flex:1}
.select__menu{border:1px solid #999;background:#fff}.select__option{padding:.3rem}
.select__option:hover{background:#def}</style>"""


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(
        f"<!doctype html><html><head><title>{html.escape(title)}</title>"
        f'<meta name="ats" content="mock-ats">{STYLE}</head><body>{body}</body></html>',
        status_code=status)


def _company(board: str) -> str:
    return board.replace("-", " ").title()


def _field(label: str, name: str, kind: str = "text", required: bool = False,
           extra: str = "") -> str:
    req = " required" if required else ""
    star = ' <span class="req">*</span>' if required else ""
    if kind == "textarea":
        control = f'<textarea id="{name}" name="{name}" rows="4"{req}></textarea>'
    else:
        control = f'<input id="{name}" name="{name}" type="{kind}"{req}{extra}>'
    return f'<label for="{name}">{label}{star}</label>{control}'


def _combo(label: str, name: str, options: list[str], required: bool = False) -> str:
    """A custom dropdown with react-select's markup, as on Greenhouse's newer boards. The value
    travels in a hidden input; options exist in the DOM only while the menu is open."""
    req = ' aria-required="true"' if required else ""
    star = ' <span class="req">*</span>' if required else ""
    data = html.escape(json.dumps(options))
    return (f'<div class="select__container" data-options="{data}">'
            f'<label id="{name}-label" for="{name}">{label}{star}</label>'
            '<div class="select-shell"><div class="select__control">'
            '<div class="select__value-container"><div class="select__placeholder">Select...'
            f'</div><input id="{name}" class="select__input" role="combobox" type="text" '
            f'aria-expanded="false" aria-haspopup="true" aria-autocomplete="list"{req} '
            f'aria-labelledby="{name}-label" autocomplete="off" value=""></div>'
            '<div class="select__indicators">&#9662;</div></div></div>'
            f'<input type="hidden" name="{name}" value=""></div>')


COMBO_JS = """<script>
// A small stand-in for react-select: opens on mousedown or ArrowDown, filters as you type,
// selects on click, closes on Escape or blur.
document.querySelectorAll('.select__container').forEach((box, n) => {
  const all = JSON.parse(box.dataset.options);
  const input = box.querySelector('input[role=combobox]');
  const hidden = box.querySelector('input[type=hidden]');
  const control = box.querySelector('.select__control');
  const values = box.querySelector('.select__value-container');
  let menu = null;
  const close = () => { if (menu) { menu.remove(); menu = null; }
    input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-controls'); };
  const open = () => {
    close();
    menu = document.createElement('div');
    menu.className = 'select__menu';
    const list = document.createElement('div');
    list.className = 'select__menu-list'; list.setAttribute('role', 'listbox');
    list.id = 'react-select-' + n + '-listbox';
    const q = input.value.toLowerCase();
    all.filter((o) => o.toLowerCase().includes(q)).forEach((o) => {
      const opt = document.createElement('div');
      opt.className = 'select__option'; opt.setAttribute('role', 'option');
      opt.textContent = o;
      opt.addEventListener('mousedown', (e) => e.preventDefault());
      opt.addEventListener('click', () => {
        hidden.value = o; input.value = '';
        values.querySelector('.select__placeholder, .select__single-value')?.remove();
        const v = document.createElement('div'); v.className = 'select__single-value';
        v.textContent = o; values.prepend(v); close();
      });
      list.append(opt);
    });
    menu.append(list); box.append(menu);
    input.setAttribute('aria-expanded', 'true'); input.setAttribute('aria-controls', list.id);
  };
  control.addEventListener('mousedown', (e) => { if (e.button === 0) { input.focus(); open(); } });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown') open();
    if (e.key === 'Escape') close();
  });
  input.addEventListener('input', open);
  input.addEventListener('blur', () => setTimeout(close, 0));
});
</script>"""


def _select(label: str, name: str, options: list[str], required: bool = False) -> str:
    req = " required" if required else ""
    star = ' <span class="req">*</span>' if required else ""
    opts = '<option value="">Select…</option>' + "".join(
        f'<option value="{html.escape(o)}">{html.escape(o)}</option>' for o in options)
    return (f'<label for="{name}">{label}{star}</label>'
            f'<select id="{name}" name="{name}"{req}>{opts}</select>')


def _radio(legend: str, name: str, options: list[str], required: bool = False) -> str:
    req = " required" if required else ""
    star = ' <span class="req">*</span>' if required else ""
    items = "".join(
        f'<label><input type="radio" name="{name}" value="{html.escape(o)}"{req}> '
        f"{html.escape(o)}</label>" for o in options)
    return f"<fieldset><legend>{legend}{star}</legend>{items}</fieldset>"


@app.get("/{board}/jobs/{job_id}", response_class=HTMLResponse)
async def form(board: str, job_id: str, request: Request) -> HTMLResponse:
    company = _company(board)
    sel = _combo if job_id.startswith("remix-") else _select
    if job_id.startswith("login-") and request.cookies.get("mock_session") != "ok":
        return RedirectResponse(f"/login?next=/{board}/jobs/{job_id}", status_code=302)  # type: ignore[return-value]
    if job_id.startswith("closed-"):
        return _page("Job closed", "<h1>This job is no longer accepting applications</h1>", 410)
    posting = {"@context": "https://schema.org", "@type": "JobPosting",
               "title": "Senior SDET", "hiringOrganization": {"@type": "Organization",
                                                              "name": company},
               "jobLocation": {"@type": "Place", "address": {"addressLocality": "Remote"}},
               "description": "<p>Own Playwright and Selenium automation in Python, API tests "
                              "with Postman, CI/CD with Jenkins, and SQL data checks.</p>"}
    parts = [
        # Structured data, as many real job pages carry it (the extension reads it).
        f'<script type="application/ld+json">{json.dumps(posting).replace("</", "<\\/")}'
        "</script>",
        f"<h1>Apply to {html.escape(company)}</h1>",
        f'<p class="job-ref">Job {html.escape(job_id)}</p>',
        f'<form id="application-form" method="post" action="/{board}/jobs/{job_id}/apply" '
        'enctype="multipart/form-data">',
        _field("First name", "first_name", required=True),
        _field("Last name", "last_name", required=True),
        _field("Email", "email", "email", required=True),
        _field("Phone", "phone", "tel", required=True),
        _field("Location (city)", "location"),
        _field("LinkedIn profile", "linkedin", "url"),
        _field("Resume/CV", "resume", "file", required=True, extra=' accept=".pdf,.docx"'),
        _field("Cover letter", "cover_letter", "file", extra=' accept=".pdf,.docx"'),
        sel("Are you legally authorized to work in the United States?", "q_work_auth",
                ["Yes", "No"], required=True),
        _radio("Will you now or in the future require sponsorship for employment visa status?",
               "q_sponsorship", ["Yes", "No"], required=True),
        _field("What are your salary expectations?", "q_salary"),
        _field(f"Why do you want to work at {html.escape(company)}?", "q_why", "textarea"),
        '<label><input type="checkbox" name="consent_future" value="yes"> I agree that my '
        "details may be kept for future openings</label>",
    ]
    if job_id.startswith("custom-"):
        parts.append(_field("Describe a time you designed a Kafka consumer test harness.",
                            "q_custom", "textarea", required=True))
    parts += [
        "<fieldset><legend>Voluntary self-identification</legend>",
        sel("Gender", "eeo_gender", ["Male", "Female", "Non-binary",
                                         "I don't wish to answer"]),
        sel("Veteran status", "eeo_veteran", ["I am a protected veteran",
                                                  "I am not a protected veteran",
                                                  "I don't wish to answer"]),
        "</fieldset>",
    ]
    if job_id.startswith("captcha-"):
        parts.append('<div class="g-recaptcha" data-sitekey="mock-site-key"></div>'
                     '<input type="hidden" name="g-recaptcha-response" required>')
    parts.append('<button type="submit" id="submit_app">Submit application</button></form>')
    if job_id.startswith("remix-"):
        parts.append(COMBO_JS)
    return _page(f"{company} — application", "".join(parts))


@app.get("/login", response_class=HTMLResponse)
async def login() -> HTMLResponse:
    return _page("Sign in", '<h1>Sign in to continue</h1><form id="login"><label for="u">Email'
                            '</label><input id="u" name="username" type="email"><label for="p">'
                            'Password</label><input id="p" name="password" type="password">'
                            '<button>Sign in</button></form>')


@app.post("/{board}/jobs/{job_id}/apply", response_class=HTMLResponse)
async def apply(board: str, job_id: str, request: Request) -> HTMLResponse:
    form = await request.form()
    if job_id.startswith("error-"):
        return _page("Error", "<h1>Something went wrong</h1><p>Please try again later.</p>", 500)
    if job_id.startswith("captcha-") and not form.get("g-recaptcha-response"):
        return _page("Error", '<div class="error">Please complete the CAPTCHA.</div>', 400)
    missing = [k for k in ("first_name", "last_name", "email", "phone", "q_work_auth",
                           "q_sponsorship") if not form.get(k)]
    resume = form.get("resume")
    if not resume or not getattr(resume, "filename", ""):
        missing.append("resume")
    if missing:
        return _page("Error", f'<div class="error">Missing required fields: '
                              f'{", ".join(missing)}</div>', 400)
    email = str(form.get("email")).lower()
    existing = next((s for s in SUBMISSIONS if s["job"] == f"{board}/{job_id}"
                     and s["email"] == email), None)
    if existing:
        return _page("Already applied", f'<h1>You have already applied</h1><p class="confirmation">'
                                        f'Confirmation number: <strong id="confirmation-number">'
                                        f'{existing["confirmation"]}</strong></p>')
    if job_id.startswith("slow-"):
        await asyncio.sleep(8)
    conf = f"MOCK-{secrets.token_hex(4).upper()}"
    files = {k: v.filename for k, v in form.items() if hasattr(v, "filename") and v.filename}
    SUBMISSIONS.append({
        "job": f"{board}/{job_id}", "email": email, "confirmation": conf,
        "received_at": datetime.now(UTC).isoformat(), "files": files,
        "fields": {k: str(v) for k, v in form.items() if not hasattr(v, "filename")},
    })
    return RedirectResponse(f"/confirmation/{conf}", status_code=303)  # type: ignore[return-value]


@app.get("/confirmation/{conf}", response_class=HTMLResponse)
async def confirmation(conf: str) -> HTMLResponse:
    return _page("Application received", '<h1>Thank you for applying!</h1><p class="confirmation">'
                                         'Your application was received. Confirmation number: '
                                         f'<strong id="confirmation-number">{html.escape(conf)}'
                                         "</strong></p>")


@app.get("/api/applications")
async def list_submissions(job: str, email: str) -> JSONResponse:
    found = [{"confirmation": s["confirmation"], "received_at": s["received_at"]}
             for s in SUBMISSIONS if s["job"] == job and s["email"] == email.lower()]
    return JSONResponse(found)


@app.get("/api/submissions")
async def all_submissions() -> JSONResponse:
    return JSONResponse(SUBMISSIONS)


@app.post("/api/reset")
async def reset() -> JSONResponse:
    SUBMISSIONS.clear()
    return JSONResponse({"ok": True})
