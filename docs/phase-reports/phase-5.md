# Phase 5 report: dashboard

## What was implemented

A Next.js 16 (App Router, React 19, TypeScript) dashboard in `frontend/`, served on port 3000. The browser talks only to the Next server, which proxies `/api` to FastAPI. That keeps the refresh token a first-party httpOnly cookie and avoids CORS. The access token lives only in memory; a 401 triggers one refresh and one retry, and a reload restores the session from the cookie.

| Page | What it does |
|---|---|
| Sign in, Create account | Email and password auth (12-character minimum on sign-up) |
| Overview | Counts for the last 7 days, documents waiting for approval, best matches, recent agent runs, a "search now" button, and a prompt to upload or verify the resume |
| Jobs | Filter by text, state, work mode and posting age; sort by match, posting date or discovery; shortlist or dismiss; source and Adzuna attribution shown |
| Job detail | Score breakdown per criterion with evidence, confirmed matches and skills not evidenced; job analysis with legitimacy warnings; prepare an application (with an explicit override for jobs that fail the rules); generate resume and cover-letter versions; posting text rendered as plain text (no HTML injection) |
| Applications | Grouped by "needs you", "in preparation", "applied" and "closed" |
| Application detail | Approval card for the document pair, timeline of every status change and who made it, approvals history, manual outcome tracking (interview, rejection, applied by hand), resume and cover-letter previews and downloads |
| Profile & resume | Upload (PDF, DOCX, TXT), parse summary, re-parse, delete; review every extracted fact (verify, reject, correct), verify all, add missing skills; contact details; saved answers to common questions with sensitive and reuse flags |
| Job preferences | Titles, locations, industries, exclusions, work modes, employment types, salary, freshness, minimum score, scoring weight sliders (normalized to 100%); employer board watchlist with suggested companies |
| Automation | Emergency pause, the three modes with plain explanations, limits, password confirmation for autonomous mode, and a notice that live submission is off in this build |
| Agent activity | Every run with status, duration and tokens; per-run log lines and summary data |
| Notifications | In-app notifications with mark read and mark all read |
| Reports | Discovery, match quality, score distribution, application pipeline, agent runs and token use over 7, 30 or 90 days |

The top bar shows the current mode and a pause button on every page.

### Backend additions for the dashboard

- `GET /notifications`, `POST /notifications/{id}/read`, `POST /notifications/read-all`
- `GET /reports/summary?days=`
- Notifications are created when a search finds jobs above the user's minimum score and when documents are ready for approval. Their text holds job titles, companies, counts and in-app links only, never resume content or contact details.
- The checkpoint setup command reads `MIGRATION_DATABASE_URL` directly, so the migrate step does not need the app's secrets.

### Deployment

`frontend/Dockerfile` builds a standalone Next server running as a non-root user. The compose stack gains a `web` service on port 3000. CI gains a `frontend` job (typecheck, tests, build). Security headers: `X-Frame-Options: DENY`, `nosniff`, `same-origin` referrer.

## Tests performed

- Backend: `pytest` **81 passed** (1 new test for notifications and reports, including isolation). `ruff` and `mypy` clean.
- Frontend: `tsc` clean; `vitest` **10 passed** (formatting helpers, API error parsing, match explanation, resume preview, badges); `next build` succeeded for all 13 routes.
- Docker: the web image built and served `/login` with the security headers.
- **Browser walkthrough** (`e2e/dashboard_smoke.py`, real Chrome, live API, Postgres, mock jobs, no LLM): register → preferences → upload synthetic resume → verify facts → search → open job → prepare application → approve documents → agent activity → notifications → reports → pause and resume → reload keeps the session → sign out → protected pages redirect to sign-in. **Passed.** It found two bugs that are now fixed: the top-bar status did not update when pausing from the Automation page, and freshness labels showed raw codes.

## Known limitations

- The browser test is a script run by hand against a running stack, not part of CI yet (Phase 8).
- No accessibility audit beyond labelled controls and keyboard-usable native elements.
- Editing a cover letter from a job page saves a new version but does not swap it into an existing application; regenerating does.
- Resume versions can only be regenerated, not edited by hand.
- Analytics are counts and distributions; no response-rate trends until real applications exist.

## Running

`docker compose up --build`, then open http://localhost:3000. For local development see the README.
