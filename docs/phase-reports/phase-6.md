# Phase 6 report: application automation

## What was implemented

| Part | Module | What it does |
|---|---|---|
| Mock ATS | `backend/mock_sites/ats.py` | A stand-in employer application site (compose service `mock-ats`, port 8100). Standard form with identity fields, resume and cover-letter uploads, work authorization, sponsorship, salary, a "why us" essay and voluntary EEO questions. Job-id prefixes switch on CAPTCHA, sign-in wall, server error, slow (lost) response, a required unknown question, or a closed posting. A status API lets the agent verify a submission. |
| Field discovery | `app/automation/fields.py` | Reads every control of the form with its visible label (label, enclosing label, aria-label, radio legend), required flag and options. |
| Field mapping | `app/automation/mapping.py` | Profile → identity fields; approved documents → uploads; **saved, confirmed answers only** → screening questions (matched by key or wording); select and radio answers must match an option. Sensitive questions (gender, race, veteran, disability, age, date of birth...) use a saved answer only when the user marked it reusable; otherwise left blank if optional and escalated if required. Unknown required questions and password fields are escalated. Nothing is guessed or generated. |
| ATS adapters | `app/automation/adapters/` | Adapter interface (recognize site, verify destination, detect CAPTCHA, sign-in or closed posting, extract, fill, submit, read confirmation, check status). `MockATSAdapter` (tested) and `GreenhouseAdapter` for Greenhouse-hosted forms (written, **not run against live Greenhouse**). |
| Application agent | `app/agents/application/agent.py` | Preview mode: open the official URL, verify it, fill the form, screenshot (stored encrypted), save each answer (encrypted) with its source, and create a submission approval whose hash covers exactly what will be sent. Submit mode: re-fill, require the same hash as the approved preview, record SUBMITTING durably before the click, then record APPLIED with the confirmation number, FAILED on a 4xx rejection, or SUBMISSION_UNCERTAIN otherwise. |
| Orchestrator | `app/agents/orchestrator/graph.py` | After document approval in assisted or autonomous mode: `fill_preview` → `submission_approval` (second LangGraph interrupt, assisted only) → `submit`. A separate entry, "prepare submission", fills and submits an application that is already ready to submit. |
| API | `app/api/v1/applications.py` | `POST /applications/{id}/submission`, `POST /applications/{id}/submission/decision`, `POST /applications/{id}/verify-submission`, `POST /applications/{id}/not-submitted`, `GET /applications/{id}/answers`, `GET /applications/{id}/preview.png` |
| Dashboard | `frontend/.../applications/[id]/submission.tsx` | "Prepare submission", a table of every answer with where it came from, fields left blank, form screenshot, "Approve and submit" or "Don't submit", the list of questions that need the user's answer, the CAPTCHA or sign-in notice, and "Check status" or "It did not go through" for unconfirmed submissions. |

## Safety rules and how they are enforced

- **Live submission is off.** Unless `LIVE_SUBMISSION_ENABLED=true`, the agent refuses to open any host outside `SUBMISSION_ALLOWED_HOSTS` (the mock ATS). Not enabled anywhere, and never tested against a real employer.
- **Research-only mode and the pause switch** stop the agent before a browser opens.
- **Documents must be approved**; the agent checks this again before filling.
- **CAPTCHAs and sign-in walls** stop the agent and create a "manual action" request; nothing is solved or bypassed.
- **Assisted mode** submits only after the user approves the preview, and only if the form and answers still hash to the approved value.
- **Duplicate prevention:** one application per user and job (DB constraint); a single row lock held for every run; APPLIED applications cannot be submitted again; three concurrent submit calls produce exactly one submission.
- **Uncertain results:** SUBMITTING is committed before the click. If the site answers with an error, an immediate "no record" from the ATS releases the application for retry. After a timeout or crash, a "no record" is not trusted for 10 minutes, so it stays uncertain until the ATS confirms it, the grace period passes, or the user says it did not go through.
- **Daily and total limits** apply to every submission.

## Tests performed

- Backend `pytest`: **101 passed** (20 new: 6 mapping unit tests and 14 browser tests that drive headless Chrome against the mock ATS). `ruff` and `mypy` clean.
- Browser tests cover: assisted fill, preview, approve, submit with confirmation and exact submitted values; no second submission; autonomous mode; research-only never opens a form; CAPTCHA stops; an unknown required question is escalated and works once answered; server error then verified safe retry; lost response stays uncertain then verified as applied; crash after the click stays uncertain until the user confirms; browser failure before submit changes nothing and a retry works; changed answers invalidate the approved preview; real employer hosts refused; pause and daily limit; concurrent submits; other users get 404.
- Dashboard: `tsc` clean, `vitest` 10 passed, `next build` succeeded. The browser walkthrough (`e2e/dashboard_smoke.py`) now also switches to assisted mode, saves two answers, approves the documents, reviews the filled form and submits it to the mock ATS. **Passed.**

## Known limitations

- **Greenhouse adapter is untested** against real boards (network blocked here, and live use is not authorized). Many Greenhouse boards use reCAPTCHA, which the agent will correctly hand back to the user.
- The backend Docker image now installs Chromium with `playwright install --with-deps`. That download is blocked in this environment, so the updated image build was not verified here; CI installs Chromium the same way.
- Approving documents or a submission runs the browser inside the API request when Celery runs eagerly; queueing those steps for workers is Phase 7.
- Name splitting from the resume puts a middle initial into the last name ("Q Tester"); users can correct it in the profile, and the preview shows it before anything is sent.
- No adapters yet for Lever, Workday, Ashby or iCIMS.

## Remaining tasks

Phase 7: queue pipeline and submission steps on workers, scheduled end-to-end runs, recovery sweeps (stale SUBMITTING, expired approvals, stuck locks), email notifications, daily and weekly reports, agent health. Phase 8: hardening, CI browser tests, deployment docs, final report.

## Running

`docker compose up --build` now also starts `mock-ats`. Set the mode to Assisted on the Automation page, save answers for work authorization and sponsorship in your profile, prepare an application from a mock job, approve the documents, check the filled form and approve the submission.
