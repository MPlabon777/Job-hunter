"""A mock applicant tracking system for development and tests. Never a real employer.

    uvicorn mock_sites.ats:app --port 8100

Forms live at /{board}/jobs/{job_id}. The job id prefix picks a behaviour:

    captcha-*    the form carries a CAPTCHA (agents must stop and ask the user)
    login-*      the form requires signing in first
    error-*      submitting fails with a server error
    slow-*       submitting takes ~8 s (lets tests lose the response and verify later)
    custom-*     adds a required free-text question no saved answer covers
    remix-*      laid out like Greenhouse's new job boards: dropdowns are react-select style
                 widgets (an input with role=combobox, options rendered only when opened, no
                 aria-controls), the form sits in one page-wide "container", the phone field
                 has a country picker whose ~240 [role=option] entries are always in the DOM,
                 and race/ethnicity offers only finer categories ("South Asian", ...)
    hydrate-*    behaves like a server-rendered React page: shortly after load, and again
                 soon after the form is first filled, the form is swapped for a fresh empty
                 copy and nodes the page did not render are dropped (as React hydration
                 does), so anything filled or inserted too early is lost
    refuse-*     submitting is refused like a site that turns away automated browsers ("We
                 couldn't process your request. Please access the application from a
                 different browser and try again."); nothing is recorded
    closed-*     the posting is closed
    anything     a standard form with common screening and voluntary EEO questions

/{board}/postings/{job_id} is a job posting with no form, linking to the application.

/careers/positions/{slug} is a company career site with no known ATS: a multi-step
application whose first page has no <form>, then questions on the same address, then a
second page with the final submit.

/workable/{account}/j/{code}/apply/ copies the Workable markup found on a real form (icon-only
drop zone label, radio groups named by aria-labelledby).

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

# Look-alikes of real ATS families (/<family>-mock/...), registered before the generic
# /{board}/jobs/{job_id} route so they take precedence. They record into the same list.
from mock_sites import ats_families  # noqa: E402

ats_families.SUBMISSIONS = SUBMISSIONS
app.include_router(ats_families.router)

STYLE = """<style>body{font-family:sans-serif;max-width:720px;margin:2rem auto;padding:0 1rem}
label{display:block;margin:.8rem 0 .2rem}input,select,textarea{width:100%;padding:.4rem}
input[type=radio],input[type=checkbox]{width:auto;margin-right:.4rem}
.visually-hidden{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}
[role=radio]{display:inline-block;border:1px solid #999;padding:.3rem .8rem;margin:.2rem}
[role=radio][aria-checked=true]{background:#def}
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
    return (f'<div class="select" data-options="{data}">'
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
document.querySelectorAll('[data-options]').forEach((box, n) => {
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
    input.setAttribute('aria-expanded', 'true');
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


# Simulated hydration. The form is captured as the server sent it; "hydrating" swaps the
# live form for that pristine copy and removes foreign children of <html> and <body>. It runs
# once ?hydrate_ms after load (default 1500) and once more 1500 ms after the first input
# event that follows, which is when an early fill would be wiped. body[data-hydrated] counts.
HYDRATE_JS = """<script>
(function () {
  var form = document.getElementById('application-form');
  var pristine = form.outerHTML;
  var htmlKids = Array.prototype.slice.call(document.documentElement.children);
  var bodyKids = Array.prototype.slice.call(document.body.children);
  var count = 0, armed = false, rerenders = 0;
  function hydrate() {
    Array.prototype.slice.call(document.documentElement.children).forEach(function (n) {
      if (htmlKids.indexOf(n) < 0) n.remove(); });
    Array.prototype.slice.call(document.body.children).forEach(function (n) {
      if (bodyKids.indexOf(n) < 0 && n.tagName !== 'FORM') n.remove(); });
    var box = document.createElement('div');
    box.innerHTML = pristine;
    document.getElementById('application-form').replaceWith(box.firstElementChild);
    count += 1;
    document.body.setAttribute('data-hydrated', String(count));
  }
  var ms = parseInt(new URLSearchParams(location.search).get('hydrate_ms') || '1500', 10);
  setTimeout(function () {
    hydrate();
    armed = true;
  }, ms);
  document.addEventListener('input', function () {
    if (!armed || rerenders) return;
    rerenders = 1;
    setTimeout(hydrate, 1500);
  }, true);
})();
</script>"""


# Greenhouse's phone field carries a country picker whose options are always in the page.
COUNTRIES = ["Afghanistan", "Albania", "Algeria", "Andorra", "Angola", "Argentina", "Armenia",
             "Australia", "Austria", "Bangladesh", "Belgium", "Brazil", "Canada", "Chile",
             "China", "Colombia", "Denmark", "Egypt", "France", "Germany", "India", "Japan",
             "Mexico", "Norway", "Pakistan", "Spain", "Sweden", "United Kingdom",
             "United States"]
CODES = ["93", "355", "213", "376", "244", "54", "374", "61", "43", "880", "32", "55", "1",
         "56", "86", "57", "45", "20", "33", "49", "91", "81", "52", "47", "92", "34", "46",
         "44", "1"]


def _phone_with_country() -> str:
    items = "".join(f'<li class="iti__country" role="option">{c}+{code}</li>'
                    for c, code in zip(COUNTRIES, CODES, strict=True))
    return ('<div class="phone-input"><button type="button" class="iti__selected-flag" '
            'aria-haspopup="listbox">+1</button>'
            '<ul class="iti__country-list" role="listbox" '
            f'style="max-height:0;overflow:hidden;margin:0;padding:0">{items}</ul>'
            + _field("Phone", "phone", "tel", required=True) + "</div>")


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
    remix = job_id.startswith("remix-")
    sel = _combo if remix else _select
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
        '<div class="application--container">' if remix else "",
        _field("First name", "first_name", required=True),
        _field("Last name", "last_name", required=True),
        _field("Email", "email", "email", required=True),
        _phone_with_country() if remix else _field("Phone", "phone", "tel", required=True),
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
    ]
    if remix:
        # Only finer categories: a saved "Asian" matches none of them exactly.
        parts.append(sel("Race/Ethnicity", "eeo_race", ["East Asian", "South Asian",
                                                        "Southeast Asian", "White",
                                                        "Black or African American",
                                                        "I don't wish to answer"]))
    parts.append("</fieldset>")
    if job_id.startswith("captcha-"):
        parts.append('<div class="g-recaptcha" data-sitekey="mock-site-key"></div>'
                     '<input type="hidden" name="g-recaptcha-response" required>')
    parts.append('<button type="submit" id="submit_app">Submit application</button>')
    parts.append("</div></form>" if remix else "</form>")
    if job_id.startswith("remix-"):
        parts.append(COMBO_JS)
    if job_id.startswith("hydrate-"):
        parts.append(HYDRATE_JS)
    return _page(f"{company} — application", "".join(parts))


@app.get("/{board}/postings/{job_id}", response_class=HTMLResponse)
async def posting_page(board: str, job_id: str) -> HTMLResponse:
    """A job posting with no form on it: a description and a link to the application."""
    company = _company(board)
    data = {"@context": "https://schema.org", "@type": "JobPosting", "title": "Senior SDET",
            "hiringOrganization": {"@type": "Organization", "name": company},
            "jobLocation": {"@type": "Place", "address": {"addressLocality": "Remote"}},
            "description": "<p>Own Playwright automation in Python, test Kafka event streams, "
                           "and run suites on Kubernetes.</p>"}
    return _page(f"Senior SDET at {company}",
                 f'<script type="application/ld+json">{json.dumps(data)}</script>'
                 "<h1>Senior SDET</h1><p>Own Playwright automation in Python, test Kafka event "
                 "streams, and run suites on Kubernetes.</p>"
                 f'<a href="/{html.escape(board)}/jobs/{html.escape(job_id)}">Apply</a>')


REFUSED_HTML = ('<div class="error" role="alert"><h1>Oops!</h1><p>We couldn\'t process your '
                'request. Please access the application from a different browser and try '
                "again.</p></div>")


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
    if job_id.startswith("refuse-"):
        return _page("Request blocked", REFUSED_HTML, 403)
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


# ---- a company career site with no known applicant tracking system --------------------------
#
# /careers/positions/{slug} is a multi-step application as many company sites build it: no
# <form> element on the first page, labels in their own words ("E-mail address", "Upload your
# CV"), a "Next" button that swaps in the questions on the same address, then "Continue" to a
# second page (a real <form>) with the self-identification questions and the final submit.

CAREERS_STEP1 = """
<div id="apply" class="apply-flow">
  <h2>Your details</h2>
  <div class="row"><label for="fullName">Full name *</label>
    <input id="fullName" type="text" aria-required="true"></div>
  <div class="row"><label for="mail">E-mail address *</label>
    <input id="mail" type="email" aria-required="true"></div>
  <div class="row"><label for="mobile">Mobile phone</label><input id="mobile" type="tel"></div>
  <div class="row"><label for="cv">Upload your CV *</label>
    <input id="cv" type="file" accept=".pdf,.docx"></div>
  <button type="button" id="next">Next</button>
</div>
<script>
(function () {
  var step2 = '<h2>A few questions</h2>' +
    '<div class="row"><label for="auth">Are you legally authorized to work in the United ' +
    'States?</label><select id="auth" required><option value="">Choose</option>' +
    '<option>Yes</option><option>No</option></select></div>' +
    '<fieldset><legend>Will you now or in the future require sponsorship for employment visa ' +
    'status?</legend><label><input type="radio" name="sponsor" value="Yes"> Yes</label>' +
    '<label><input type="radio" name="sponsor" value="No"> No</label></fieldset>' +
    '<div class="row"><label for="pay">What are your salary expectations?</label>' +
    '<input id="pay" type="text"></div>' +
    '<div class="row"><label for="why">Why do you want to work at Northwind?</label>' +
    '<textarea id="why" rows="4"></textarea></div>' +
    '<button type="button" id="continue">Continue</button>';
  document.getElementById('next').addEventListener('click', function () {
    var box = document.getElementById('apply');
    var d = { name: document.getElementById('fullName').value,
              email: document.getElementById('mail').value,
              cv: (document.getElementById('cv').files[0] || {}).name || '' };
    sessionStorage.setItem('northwind-step1', JSON.stringify(d));
    box.innerHTML = step2;
    document.body.setAttribute('data-step', '2');
    document.getElementById('continue').addEventListener('click', function () {
      var a = { auth: document.getElementById('auth').value,
                pay: document.getElementById('pay').value,
                why: document.getElementById('why').value };
      sessionStorage.setItem('northwind-step2', JSON.stringify(a));
      location.href = location.pathname + '/review';
    });
  });
})();
</script>"""


@app.get("/careers/positions/{slug}", response_class=HTMLResponse)
async def careers_job(slug: str) -> HTMLResponse:
    return _page("Senior SDET | Careers at Northwind",
                 "<header><nav>Northwind Careers</nav>"
                 '<input type="search" aria-label="Search jobs" placeholder="Search jobs">'
                 "</header><h1>Senior SDET</h1>"
                 '<p class="location">Remote, United States</p>'
                 "<p>Own Playwright and Selenium automation in Python, API tests with Postman, "
                 "CI/CD with Jenkins, and SQL data checks.</p>" + CAREERS_STEP1)


@app.get("/careers/positions/{slug}/review", response_class=HTMLResponse)
async def careers_review(slug: str) -> HTMLResponse:
    return _page("Application: Senior SDET | Northwind", f"""
<h1>Almost done</h1>
<form id="final" method="post" action="/careers/positions/{html.escape(slug)}/submit">
  <input type="hidden" name="step1" id="step1"><input type="hidden" name="step2" id="step2">
  <fieldset><legend>Voluntary self-identification</legend>
  {_select("Gender", "gender", ["Male", "Female", "Non-binary", "I don't wish to answer"])}
  {_select("Veteran status", "veteran", ["I am a protected veteran",
                                        "I am not a protected veteran",
                                        "I don't wish to answer"])}
  </fieldset>
  <label><input type="checkbox" name="terms" value="yes" required> I confirm the information
  I gave is accurate</label>
  <button type="submit" name="action" value="back">Back</button>
  <button type="submit" id="submit_app">Submit application</button>
</form>
<script>
document.getElementById('step1').value = sessionStorage.getItem('northwind-step1') || '';
document.getElementById('step2').value = sessionStorage.getItem('northwind-step2') || '';
</script>""")


@app.post("/careers/positions/{slug}/submit", response_class=HTMLResponse)
async def careers_submit(slug: str, request: Request) -> HTMLResponse:
    form = await request.form()
    conf = f"NW-{secrets.token_hex(4).upper()}"
    fields = {k: str(v) for k, v in form.items()}
    SUBMISSIONS.append({
        "job": f"careers/{slug}", "email": json.loads(fields.get("step1") or "{}").get("email", ""),
        "confirmation": conf, "received_at": datetime.now(UTC).isoformat(), "files": {},
        "fields": fields,
    })
    return RedirectResponse(f"/confirmation/{conf}", status_code=303)  # type: ignore[return-value]


# ---- Workable-style form ---------------------------------------------------------------
#
# /workable/{account}/j/{code}/apply/ copies the markup that tripped the extension on a real
# Workable form: the resume drop zone's <label for> holds only an icon whose <svg> carries
# fallback text, the input is named by aria-labelledby (a "Resume" span plus a description),
# and yes/no questions are <fieldset role="radiogroup"> groups without a <legend>, named by
# aria-labelledby, whose options are div[role=radio] around a radio input and a "YES" span.

_SVG = ('<svg viewBox="0 0 24 24" width="24" height="24"><title>upload</title>'
        "<text>SVGs not supported by this browser.</text></svg>")


def _wk_text(name: str, label: str, kind: str = "text", required: bool = True) -> str:
    req = ' required aria-required="true"' if required else ""
    return (f'<div class="field" data-ui="{name}"><span id="{name}_label" class="label">'
            f'{label}{" *" if required else ""}</span><input id="{name}" name="{name}" '
            f'type="{kind}" aria-labelledby="{name}_label"{req}></div>')


def _wk_yes_no(qid: str, question: str) -> str:
    opts = "".join(
        f'<div role="radio" aria-checked="false" tabindex="0" class="option" '
        f'data-ui="option-{v}"><input type="radio" name="{qid}" value="{v}" tabindex="-1" '
        f'class="visually-hidden"><span class="option-text">{t}</span></div>'
        for v, t in (("true", "YES"), ("false", "NO")))
    return (f'<div class="field"><span id="{qid}_label" class="question">{question} *</span>'
            f'<fieldset role="radiogroup" data-ui="{qid}" aria-labelledby="{qid}_label" '
            f'aria-required="true">{opts}</fieldset></div>')


WK_JS = """<script>
document.querySelectorAll('[role=radio]').forEach(function (opt) {
  var input = opt.querySelector('input');
  function sync() {
    document.querySelectorAll('input[name="' + input.name + '"]').forEach(function (i) {
      i.closest('[role=radio]').setAttribute('aria-checked', String(i.checked)); });
  }
  opt.addEventListener('click', function (e) {
    if (e.target !== input) { input.checked = true; input.dispatchEvent(new Event('change',
      { bubbles: true })); }
    sync();
  });
  input.addEventListener('change', sync);
});
</script>"""


@app.get("/workable/{account}/j/{code}/apply/", response_class=HTMLResponse)
async def workable_form(account: str, code: str) -> HTMLResponse:
    company = _company(account)
    body = (
        f'<h1>Senior QA Engineer</h1><p class="company">{html.escape(company)}</p>'
        f'<form data-ui="application-form" method="post" '
        f'action="/workable/{html.escape(account)}/j/{html.escape(code)}/submit" '
        'enctype="multipart/form-data">'
        "<h2>Personal information</h2>"
        + _wk_text("firstname", "First name") + _wk_text("lastname", "Last name")
        + _wk_text("email", "Email", "email") + _wk_text("phone", "Phone", "tel")
        + '<div class="field" data-ui="resume-field"><span id="input_files_label" '
          'class="label">Resume *</span>'
          f'<label for="input_files_input" class="dropzone">{_SVG}</label>'
          '<span id="description_input_files_input" class="hint">Upload a file or drag and '
          f'drop here {_SVG} (.pdf, .doc, .docx, .odt, .rtf)</span>'
          '<input type="file" id="input_files_input" name="resume" data-ui="resume" '
          'accept=".pdf,.doc,.docx,.odt,.rtf" class="visually-hidden" '
          'aria-labelledby="input_files_label description_input_files_input" '
          'aria-required="true"></div>'
        + '<div class="field"><span id="cover_letter_label" class="label">Cover letter</span>'
          '<textarea id="cover_letter" name="cover_letter" '
          'aria-labelledby="cover_letter_label"></textarea></div>'
        + "<h2>Questions</h2>"
        + _wk_yes_no("QA_12768168", "Are you legally authorized to work in the United States "
                     "without sponsorship?")
        + _wk_yes_no("QA_12768169", "Will you now or in the future require visa sponsorship?")
        + '<div class="field"><span id="QA_essay_label" class="label">Tell us about a time you '
          'improved a test automation framework. *</span><textarea id="QA_essay" '
          'name="QA_essay" aria-labelledby="QA_essay_label" aria-required="true" '
          'maxlength="1000"></textarea></div>'
        + '<button type="submit" data-ui="apply-button">Submit application</button></form>'
        + WK_JS)
    return _page(f"Senior QA Engineer - {company}", body)


@app.post("/workable/{account}/j/{code}/submit", response_class=HTMLResponse)
async def workable_submit(account: str, code: str, request: Request) -> HTMLResponse:
    form = await request.form()
    conf = f"WK-{secrets.token_hex(4).upper()}"
    SUBMISSIONS.append({
        "job": f"workable/{account}/{code}", "email": str(form.get("email", "")).lower(),
        "confirmation": conf, "received_at": datetime.now(UTC).isoformat(),
        "files": {k: v.filename for k, v in form.items() if hasattr(v, "filename")},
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
