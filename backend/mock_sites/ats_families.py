"""Look-alikes of real applicant tracking systems, for testing the ATS adapters offline.

Each family is served at /<family>-mock/jobs/<job_id>, the shape the mock job source builds
apply links in (token "<family>-mock"). The markup follows what each real system's
application page showed in December 2026 (Lever, Ashby, Workable, SmartRecruiters) or its
usual public structure (BambooHR, Jobvite), kept to the parts the adapters rely on: element
types, names and ids, label placement, widgets, multi-step flow, the submission request and
the confirmation text. Nothing here talks to a real employer.

Job id prefixes:
    challenge-*   clicking submit shows a CAPTCHA challenge instead of submitting (Lever, Ashby)
    captchav-*    a visible CAPTCHA checkbox on the form from the start (Lever)
    invis-*       only invisible CAPTCHAs: a button-bound reCAPTCHA and an invisible reCAPTCHA
                  frame, which must not stop the agent (Lever)
    reject-*      the site answers 200 with its own error message (Workable)
    extraq-*      step two adds a required question no saved answer covers (SmartRecruiters)
    slowstep-*    step two renders 800 ms after Next is clicked (SmartRecruiters)
    guest-*       iCIMS without sign-in: a plain application form
    anything      the normal flow
"""

import html
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

router = APIRouter()
SUBMISSIONS: list[dict[str, Any]] = []  # replaced by mock_sites.ats.SUBMISSIONS on include

AUTH_Q = "Are you legally authorized to work in the United States?"
SPONSOR_Q = "Will you now or in the future require sponsorship for employment visa status?"
STYLE = "<style>body{font-family:sans-serif;max-width:720px;margin:2rem auto}" \
        "input,select,textarea{display:block;margin:.2rem 0 .8rem}</style>"

# Appears on submit for challenge-* jobs: what a site shows when its invisible check wants a
# person to solve a puzzle. The agent must stop here.
CHALLENGE_JS = """<script>
window.__challenge = function () {
  const f = document.createElement('iframe');
  f.src = '/static/hcaptcha?frame=challenge';
  f.width = 300; f.height = 300; f.style.border = '1px solid #999';
  document.body.append(f);
};
</script>"""


def _page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse(f"<!doctype html><html><head><title>{html.escape(title)}</title>{STYLE}"
                        f"</head><body>{body}</body></html>")


def _record(family: str, job_id: str, fields: dict[str, str], files: dict[str, str]) -> str:
    conf = f"{family.upper()[:3]}-{len(SUBMISSIONS) + 1:04d}"
    SUBMISSIONS.append({"job": f"{family}-mock/{job_id}", "email": fields.get("email", "")
                        .lower(), "confirmation": conf, "fields": fields, "files": files})
    return conf


async def _form_data(request: Request) -> tuple[dict[str, str], dict[str, str]]:
    form = await request.form()
    fields: dict[str, str] = {}
    files: dict[str, str] = {}
    for k, v in form.multi_items():
        if hasattr(v, "filename"):
            if v.filename:
                files[k] = v.filename
        else:
            fields[k] = f"{fields[k]}|{v}" if k in fields else str(v)
    return fields, files


@router.get("/static/{name:path}", response_class=HTMLResponse)
async def static_frame(name: str) -> HTMLResponse:
    return HTMLResponse("<!doctype html><p>widget</p>")


# --- Lever ---------------------------------------------------------------------------------

def _lever_q(name: str, question: str, options: list[str], kind: str = "radio",
             required: bool = True) -> str:
    req = " required" if required and kind == "radio" else ""
    items = "".join(f'<li><label><input type="{kind}" name="{name}" value="{html.escape(o)}"'
                    f"{req}><span>{html.escape(o)}</span></label></li>" for o in options)
    star = '<span class="required">✱</span>' if required else ""
    return (f'<li class="application-question custom-question"><div class="application-label">'
            f'<div class="text">{html.escape(question)}{star}</div></div>'
            f'<div class="application-field"><ul>{items}</ul></div></li>')


@router.get("/lever-mock/jobs/{job_id}", response_class=HTMLResponse)
async def lever_form(job_id: str) -> HTMLResponse:
    challenge = job_id.startswith("challenge-")
    card = "cards[5b1c][field0]"
    widgets = ""
    if job_id.startswith("captchav-"):
        widgets = ('<iframe src="/static/hcaptcha?frame=checkbox" width="300" height="78" '
                   'title="hCaptcha checkbox"></iframe>')
    if job_id.startswith("invis-"):
        widgets = ('<button type="button" class="g-recaptcha" data-sitekey="mock" '
                   'data-callback="onSubmit" style="display:none">verify</button>'
                   '<iframe src="/static/recaptcha/api2/anchor?ar=1&k=mock&size=invisible" '
                   'width="256" height="60" style="position:fixed;bottom:0;right:0"></iframe>')
    body = f"""<h2>Submit your application</h2>
<form id="application-form" method="POST" action="/lever-mock/jobs/{job_id}"
      enctype="multipart/form-data">
<ul>
<li class="application-question resume"><label for="resume-upload-input">
  <div class="application-label">Resume/CV<span class="required">✱</span></div></label>
  <input type="file" name="resume" id="resume-upload-input"></li>
<li class="application-question"><label><div class="application-label">Full name
  <span class="required">✱</span></div><div class="application-field">
  <input type="text" name="name" required></div></label></li>
<li class="application-question"><label><div class="application-label">Email
  <span class="required">✱</span></div><div class="application-field">
  <input type="email" name="email" required></div></label></li>
<li class="application-question"><label><div class="application-label">Phone</div>
  <div class="application-field"><input type="text" name="phone"></div></label></li>
<li class="application-question"><label><div class="application-label">Current location
  <span class="required">✱</span></div><div class="application-field">
  <input type="text" name="location" id="location-input" required autocomplete="off">
  <input type="hidden" name="selectedLocation" id="selected-location">
  <div class="dropdown-results"></div></div></label></li>
<li class="application-question"><label><div class="application-label">Current company</div>
  <div class="application-field"><input type="text" name="org"></div></label></li>
<li class="application-question"><label><div class="application-label">LinkedIn URL</div>
  <div class="application-field"><input type="text" name="urls[LinkedIn]"></div></label></li>
</ul>
<ul>
{_lever_q(card, AUTH_Q, ["Yes", "No"])}
{_lever_q("cards[5b1c][field1]", SPONSOR_Q, ["Yes", "No"])}
{_lever_q("cards[9d2e][field0]", "Which languages do you speak?", ["English", "Spanish"],
          kind="checkbox", required=False)}
</ul>
<textarea name="comments" id="additional-information"></textarea>
<div class="h-captcha" data-size="invisible" data-sitekey="mock"></div>
{widgets}
<button type="button" id="btn-submit" class="template-btn-submit">Submit application</button>
</form>
{CHALLENGE_JS}
<script>
const loc = document.getElementById('location-input');
const results = document.querySelector('.dropdown-results');
loc.addEventListener('input', () => {{
  results.innerHTML = '';
  if (loc.value.length < 2) return;
  for (const city of [loc.value + ', United States', loc.value + ', Canada']) {{
    const d = document.createElement('div');
    d.className = 'dropdown-location'; d.textContent = city;
    d.addEventListener('click', () => {{
      loc.value = city; document.getElementById('selected-location').value = city;
      results.innerHTML = ''; }});
    results.append(d);
  }}
}});
document.getElementById('btn-submit').addEventListener('click', () => {{
  if ({'true' if challenge else 'false'}) {{ window.__challenge(); return; }}
  document.getElementById('application-form').requestSubmit();
}});
</script>"""
    return _page("Lever application", body)


@router.post("/lever-mock/jobs/{job_id}")
async def lever_submit(job_id: str, request: Request) -> Any:
    fields, files = await _form_data(request)
    missing = [k for k in ("name", "email", "location", "selectedLocation",
                           "cards[5b1c][field0]", "cards[5b1c][field1]") if not fields.get(k)]
    if "resume" not in files:
        missing.append("resume")
    if missing:
        return _page("Error", f'<div class="error">Missing: {", ".join(missing)}</div>')
    _record("lever", job_id, fields, files)
    return RedirectResponse(f"/lever-mock/jobs/{job_id}/thanks", status_code=303)


@router.get("/lever-mock/jobs/{job_id}/thanks", response_class=HTMLResponse)
async def lever_thanks(job_id: str) -> HTMLResponse:
    return _page("Thanks", "<h3>Application submitted!</h3><p>Thank you for applying.</p>")


# --- Ashby ---------------------------------------------------------------------------------

def _ashby_entry(path: str, label: str, control: str, required: bool = False) -> str:
    req = " _required_f7cvd_91" if required else ""
    return (f'<div class="_fieldEntry_1jxsh_28 ashby-application-form-field-entry" '
            f'data-field-path="{path}"><label class="_heading_f7cvd_52{req} '
            f'ashby-application-form-question-title" for="{path}">{html.escape(label)}</label>'
            f"{control}</div>")


def _ashby_yesno(path: str) -> str:
    return ('<div class="_yesno_1jxsh_149 ashby-application-form-input-yesno">'
            '<button type="button" class="ashby-application-form-input-yesno-option" '
            'aria-pressed="false" data-option="yes">Yes</button>'
            '<button type="button" class="ashby-application-form-input-yesno-option" '
            'aria-pressed="false" data-option="no">No</button>'
            f'<input type="checkbox" tabindex="-1" name="{path}"></div>')


@router.get("/ashby-mock/jobs/{job_id}", response_class=HTMLResponse)
async def ashby_form(job_id: str) -> HTMLResponse:
    challenge = job_id.startswith("challenge-")
    entries = "".join([
        _ashby_entry("_systemfield_name", "Name",
                     '<input type="text" id="_systemfield_name" name="_systemfield_name" '
                     'required>', True),
        _ashby_entry("_systemfield_email", "Email",
                     '<input type="email" id="_systemfield_email" name="_systemfield_email" '
                     'required>', True),
        _ashby_entry("_systemfield_resume", "Resume",
                     '<input type="file" id="_systemfield_resume">', True),
        _ashby_entry("_systemfield_location", "Location",
                     '<input role="combobox" aria-autocomplete="list" placeholder="Start '
                     'typing..." class="ashby-application-form-input-autocomplete">'
                     '<div class="listbox"></div>', True),
        _ashby_entry("a1-auth", AUTH_Q, _ashby_yesno("a1-auth"), True),
        _ashby_entry("a2-sponsor", SPONSOR_Q, _ashby_yesno("a2-sponsor"), True),
        _ashby_entry("a3-linkedin", "LinkedIn Profile",
                     '<input type="text" id="a3-linkedin" name="a3-linkedin">'),
    ])
    body = f"""<div class="ashby-application-form-container"><h1>Application</h1>
<div id="form">{entries}
<button type="button" class="ashby-application-form-submit-button">Submit Application</button>
</div></div>
<textarea name="g-recaptcha-response" style="display:none"></textarea>
<iframe src="/static/recaptcha/enterprise/anchor?ar=1&k=mock&size=invisible" width="256"
        height="60"
        style="visibility:hidden;position:absolute;top:-999px"></iframe>
{CHALLENGE_JS}
<script>
const answers = {{}};
fetch('/ashby-mock/api/telemetry', {{method: 'POST', body: 'load'}});
document.querySelectorAll('.ashby-application-form-input-yesno').forEach((box) => {{
  const path = box.closest('[data-field-path]').dataset.fieldPath;
  box.querySelectorAll('button').forEach((b) => b.addEventListener('click', () => {{
    box.querySelectorAll('button').forEach((o) => o.setAttribute('aria-pressed', 'false'));
    b.setAttribute('aria-pressed', 'true'); answers[path] = b.dataset.option; }}));
}});
const combo = document.querySelector('[role=combobox]');
const list = document.querySelector('.listbox');
combo.addEventListener('input', () => {{
  list.innerHTML = '';
  const o = document.createElement('div'); o.setAttribute('role', 'option');
  o.textContent = combo.value + ', United States';
  o.addEventListener('click', () => {{
    combo.value = o.textContent; answers.location = o.textContent; list.innerHTML = ''; }});
  list.append(o);
}});
document.querySelector('.ashby-application-form-submit-button').addEventListener('click',
  async () => {{
    fetch('/ashby-mock/api/telemetry', {{method: 'POST', body: 'click'}});
    if ({'true' if challenge else 'false'}) {{ window.__challenge(); return; }}
    const fd = new FormData();
    fd.append('job', '{html.escape(job_id)}');
    fd.append('name', document.getElementById('_systemfield_name').value);
    fd.append('email', document.getElementById('_systemfield_email').value);
    fd.append('linkedin', document.getElementById('a3-linkedin').value);
    fd.append('location', answers.location || combo.value);
    fd.append('auth', answers['a1-auth'] || ''); fd.append('sponsor', answers['a2-sponsor'] || '');
    const file = document.getElementById('_systemfield_resume').files[0];
    if (file) fd.append('resume', file);
    const r = await fetch('/ashby-mock/api/submit?op=ApiSubmitSingleApplicationFormAction',
                          {{method: 'POST', body: fd}});
    const data = await r.json();
    setTimeout(() => {{
      document.getElementById('form').innerHTML = data.ok
        ? '<h2>Thanks for applying!</h2><p>Your application was successfully submitted.</p>'
        : '<div role="alert" class="error">' + data.error + '</div>';
    }}, 400);
  }});
</script>"""
    return _page("Ashby application", body)


@router.post("/ashby-mock/api/telemetry")
async def ashby_telemetry() -> JSONResponse:
    return JSONResponse({"ok": True})


@router.post("/ashby-mock/api/submit")
async def ashby_submit(request: Request) -> JSONResponse:
    fields, files = await _form_data(request)
    missing = [k for k in ("name", "email", "location", "auth", "sponsor") if not fields.get(k)]
    if "resume" not in files:
        missing.append("resume")
    if missing:
        return JSONResponse({"ok": False, "error": "Missing: " + ", ".join(missing)})
    _record("ashby", fields.pop("job"), fields, files)
    return JSONResponse({"ok": True})


# --- Workable ------------------------------------------------------------------------------

def _workable_radio(name: str, question: str) -> str:
    opts = "".join(f'<label><input type="radio" name="{name}" id="{name}-{o}" value="{o}" '
                   f'required><span>{o.upper()}</span></label>' for o in ("yes", "no"))
    return (f'<div class="styles--3IYUq" data-ui="{name}"><span class="styles--1FzAb">'
            f'<strong>*</strong> {html.escape(question)}</span><div role="radiogroup">{opts}'
            "</div></div>")


@router.get("/workable-mock/jobs/{job_id}", response_class=HTMLResponse)
async def workable_form(job_id: str) -> HTMLResponse:
    body = f"""<h1>Application</h1>
<form data-ui="application-form" class="styles--2I-rr" novalidate>
<label for="firstname">* First name</label><input id="firstname" name="firstname"
  data-ui="firstname" required>
<label for="lastname">* Last name</label><input id="lastname" name="lastname" required>
<label for="email">* Email</label><input id="email" name="email" type="email" required>
<label for="phone">Phone</label><input id="phone" name="phone" type="tel">
<div data-ui="resume"><input type="file" id="input_files_input_abc" data-ui="resume"
  aria-required="true"></div>
<label for="CA_1">* Linkedin</label><textarea id="CA_1" name="CA_1" required></textarea>
{_workable_radio("QA_1", AUTH_Q)}
{_workable_radio("QA_2", SPONSOR_Q)}
<label for="CA_2">Expected salary (Optional)</label><input id="CA_2" name="CA_2">
<label><input type="checkbox" name="privacy_policy" required> I consent to the collection,
  processing and storage of my personal data in line with the privacy notice.</label>
<div class="cf-turnstile" data-appearance="interaction-only"></div>
<button type="submit" data-ui="apply-button">Submit application</button>
</form>
<div id="done"></div>
<script>
document.querySelector('form').addEventListener('submit', async (e) => {{
  e.preventDefault();
  const fd = new FormData(e.target);
  fd.append('job', '{html.escape(job_id)}');
  const file = document.getElementById('input_files_input_abc').files[0];
  // (reject-* jobs: the server answers 200 with an error message)
  if (file) fd.append('resume', file);
  const r = await fetch('/workable-mock/api/apply', {{method: 'POST', body: fd}});
  const data = await r.json();
  if (data.ok) {{ e.target.remove();
    document.getElementById('done').innerHTML = '<h2>Thank you for applying!</h2>'; }}
  else document.getElementById('done').innerHTML = '<div role="alert">' + data.error + '</div>';
}});
</script>"""
    return _page("Workable application", body)


@router.post("/workable-mock/api/apply")
async def workable_submit(request: Request) -> JSONResponse:
    fields, files = await _form_data(request)
    missing = [k for k in ("firstname", "lastname", "email", "CA_1", "QA_1", "QA_2",
                           "privacy_policy") if not fields.get(k)]
    if "resume" not in files:
        missing.append("resume")
    if missing:
        return JSONResponse({"ok": False, "error": "Missing: " + ", ".join(missing)})
    if fields["job"].startswith("reject-"):
        return JSONResponse({"ok": False, "error": "You have already applied for this job."})
    _record("workable", fields.pop("job"), fields, files)
    return JSONResponse({"ok": True})


# --- SmartRecruiters (shadow DOM, two steps) ----------------------------------------------

@router.get("/smartrecruiters-mock/jobs/{job_id}")
async def sr_posting(job_id: str) -> RedirectResponse:
    return RedirectResponse(f"/smartrecruiters-mock/oneclick-ui/{job_id}", status_code=302)


@router.get("/smartrecruiters-mock/oneclick-ui/{job_id}", response_class=HTMLResponse)
async def sr_form(job_id: str) -> HTMLResponse:
    body = f"""<oc-oneclick-form></oc-oneclick-form>
<script>
const EXTRA = {'true' if job_id.startswith("extraq-") else 'false'}
  ? '<label for="q-years">How many years of Kafka consumer testing do you have?*</label>'
    + '<textarea id="q-years" required></textarea>' : '';
const STEP2_DELAY = {800 if job_id.startswith("slowstep-") else 0};
const STEP1 = `
  <label for="first-name-input">First name*</label><input id="first-name-input" required>
  <label for="last-name-input">Last name*</label><input id="last-name-input" required>
  <label for="email-input">Email*</label><input id="email-input" type="email" required>
  <label for="confirm-email-input">Confirm your email*</label>
  <input id="confirm-email-input" type="email" required>
  <label for="spl-form-element_5">Phone number</label>
  <input id="spl-form-element_5" type="tel">
  <label for="spl-dropzone-file-input-1">Resume</label>
  <input id="spl-dropzone-file-input-1" type="file" required>
  <button type="button" data-test="footer-next">Next</button>`;
const STEP2 = `
  <fieldset><legend>{AUTH_Q}</legend>
    <label><input type="radio" name="q-auth" value="Yes" required>Yes</label>
    <label><input type="radio" name="q-auth" value="No" required>No</label></fieldset>
  <label for="q-sponsor">{SPONSOR_Q}</label>
  <select id="q-sponsor" required><option value="">Select</option><option>Yes</option>
    <option>No</option></select>
  ${{EXTRA}}
  <button type="button" data-test="footer-submit">Submit</button>
  <div class="result"></div>`;
customElements.define('oc-oneclick-form', class extends HTMLElement {{
  connectedCallback() {{
    const root = this.attachShadow({{mode: 'open'}});
    root.innerHTML = STEP1;
    const data = new FormData();
    data.append('job', '{html.escape(job_id)}');
    root.querySelector('[data-test=footer-next]').addEventListener('click', () => {{
      for (const id of ['first-name-input', 'last-name-input', 'email-input',
                        'confirm-email-input']) data.append(id, root.getElementById(id).value);
      const f = root.getElementById('spl-dropzone-file-input-1').files[0];
      if (f) data.append('resume', f);
      root.innerHTML = '<p>Loading…</p>';
      setTimeout(() => {{
      root.innerHTML = STEP2;
      root.querySelector('[data-test=footer-submit]').addEventListener('click', async () => {{
        const auth = root.querySelector('input[name=q-auth]:checked');
        data.append('auth', auth ? auth.value : '');
        data.append('sponsor', root.getElementById('q-sponsor').value);
        const r = await fetch('/smartrecruiters-mock/api/apply', {{method: 'POST', body: data}});
        const out = await r.json();
        root.innerHTML = out.ok ? '<h2>Thank you for applying!</h2>'
                                : '<div role="alert">' + out.error + '</div>';
      }});
      }}, STEP2_DELAY);
    }});
  }}
}});
</script>"""
    return _page("SmartRecruiters application", body)


@router.post("/smartrecruiters-mock/api/apply")
async def sr_submit(request: Request) -> JSONResponse:
    fields, files = await _form_data(request)
    missing = [k for k in ("first-name-input", "last-name-input", "email-input", "auth",
                           "sponsor") if not fields.get(k)]
    if fields.get("email-input") != fields.get("confirm-email-input"):
        missing.append("confirm-email-input")
    if "resume" not in files:
        missing.append("resume")
    if missing:
        return JSONResponse({"ok": False, "error": "Missing: " + ", ".join(missing)})
    fields["email"] = fields["email-input"]
    _record("smartrecruiters", fields.pop("job"), fields, files)
    return JSONResponse({"ok": True})


# --- BambooHR ------------------------------------------------------------------------------

@router.get("/bamboohr-mock/jobs/{job_id}", response_class=HTMLResponse)
async def bamboo_form(job_id: str) -> HTMLResponse:
    body = f"""<h1>Apply for this job</h1>
<form method="post" action="/bamboohr-mock/jobs/{job_id}" enctype="multipart/form-data">
<label for="firstName">First Name*</label><input id="firstName" name="firstName" required>
<label for="lastName">Last Name*</label><input id="lastName" name="lastName" required>
<label for="email">Email*</label><input id="email" name="email" type="email" required>
<label for="phone">Phone*</label><input id="phone" name="phone" required>
<label for="resumeFile">Resume*</label><input id="resumeFile" name="resumeFile" type="file"
  required>
<label for="authorized">{AUTH_Q}*</label>
<select id="authorized" name="authorized" required><option value="">--</option>
  <option>Yes</option><option>No</option></select>
<button type="submit">Submit Application</button></form>"""
    return _page("BambooHR application", body)


@router.post("/bamboohr-mock/jobs/{job_id}")
async def bamboo_submit(job_id: str, request: Request) -> Any:
    fields, files = await _form_data(request)
    if not all(fields.get(k) for k in ("firstName", "lastName", "email", "phone",
                                       "authorized")) or "resumeFile" not in files:
        return _page("Error", '<div class="error">Please fill in every required field.</div>')
    _record("bamboohr", job_id, fields, files)
    return _page("Submitted", "<h2>Application submitted</h2><p>Thanks for your interest.</p>")


# --- Jobvite (two pages in one form) ------------------------------------------------------

@router.get("/jobvite-mock/jobs/{job_id}", response_class=HTMLResponse)
async def jobvite_form(job_id: str) -> HTMLResponse:
    body = f"""<h1>Apply</h1>
<form method="post" action="/jobvite-mock/jobs/{job_id}" enctype="multipart/form-data">
<div id="page1">
<label for="jv-first">First Name*</label><input id="jv-first" name="firstName" required>
<label for="jv-last">Last Name*</label><input id="jv-last" name="lastName" required>
<label for="jv-email">Email*</label><input id="jv-email" name="email" type="email" required>
<label for="jv-resume">Resume*</label><input id="jv-resume" name="resume" type="file" required>
<button type="button" id="next">Next</button></div>
<div id="page2" style="display:none">
<fieldset><legend>{SPONSOR_Q}*</legend>
<label><input type="radio" name="sponsorship" value="Yes" required>Yes</label>
<label><input type="radio" name="sponsorship" value="No" required>No</label></fieldset>
<button type="submit">Send Application</button></div></form>
<script>
document.getElementById('next').addEventListener('click', () => {{
  document.getElementById('page1').style.display = 'none';
  document.getElementById('page2').style.display = 'block'; }});
</script>"""
    return _page("Jobvite application", body)


@router.post("/jobvite-mock/jobs/{job_id}")
async def jobvite_submit(job_id: str, request: Request) -> Any:
    fields, files = await _form_data(request)
    if not all(fields.get(k) for k in ("firstName", "lastName", "email", "sponsorship")) \
            or "resume" not in files:
        return _page("Error", '<div class="error">Please fill in every required field.</div>')
    _record("jobvite", job_id, fields, files)
    return _page("Thank you", "<h2>Thank you for applying!</h2>")


# --- Account-only systems ------------------------------------------------------------------

@router.get("/workday-mock/jobs/{job_id}", response_class=HTMLResponse)
async def workday_form(job_id: str) -> HTMLResponse:
    return _page("Workday", '<h2>Start Your Application</h2><button>Apply Manually</button>'
                            '<h3>Sign In</h3><label for="e">Email Address</label>'
                            '<input id="e" type="email"><label for="p">Password</label>'
                            '<input id="p" type="password"><button>Sign In</button>'
                            '<a href="#">Create Account</a>')


@router.get("/icims-mock/jobs/{job_id}", response_class=HTMLResponse)
async def icims_form(job_id: str) -> HTMLResponse:
    if job_id.startswith("guest-"):
        return _page("iCIMS", f'<form id="icims_form" method="post" action="/icims-mock/jobs/'
                              f'{job_id}" enctype="multipart/form-data"><label for="fn">First '
                              'Name</label><input id="fn" name="firstname" required>'
                              '<label for="cv">Resume</label><input id="cv" name="resume" '
                              'type="file" required><button type="submit">Submit</button>'
                              "</form>")
    return _page("iCIMS", '<h2>Candidate Login</h2><form><label for="e">Email</label>'
                          '<input id="e" type="email"><label for="p">Password</label>'
                          '<input id="p" type="password"><button>Log In</button></form>')


@router.post("/icims-mock/jobs/{job_id}")
async def icims_submit(job_id: str, request: Request) -> Any:
    fields, files = await _form_data(request)
    if not fields.get("firstname") or "resume" not in files:
        return _page("Error", '<div class="error">Please fill in every required field.</div>')
    _record("icims", job_id, fields, files)
    return _page("Thank you", "<h2>Thank you for applying!</h2>")
