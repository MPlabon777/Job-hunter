# Daily autopilot: find recent jobs and apply to 10 a day

Job-Hunter can run on its own all day: search, score, tailor documents and submit, up to
your daily limit, without applying to the same job twice. Everything below is off by
default and is switched on per user.

## How a day runs

1. **Search.** The `beat` service starts a discovery run every
   `DISCOVERY_INTERVAL_MINUTES` (45 by default). New postings are normalized, deduplicated
   across sources and scored against your verified profile.
2. **Pick.** Each run picks the best new matches (`app/agents/orchestrator/auto_prepare.py`):
   - only postings published within your **freshness window** (Preferences, default 7
     days; use 1 to 3 for "recent only"); when a source gives no date, first-seen time counts;
   - only scores at or above your **minimum match score**, best score first, newest first on ties;
   - never a job that already has an application, a repost or cross-board copy of one
     (same company, title and location), the same title at the same company in another
     location, or a job you dismissed;
   - in autonomous mode, only jobs whose form it can fill and submit without you signing
     in, whose form has been checked on a live site, and whose site the server may submit to
     (`LIVE_SUBMISSION_ENABLED`); see "Supported application forms" below.
   - optional **strict rules** (Preferences → "Strict rules for applying on its own"): only
     jobs located in the US or US-remote (a plain "Remote" does not count), only jobs with a
     real posting date inside the window (undated jobs are skipped instead of counted from
     first-seen), and title words to skip (e.g. "hardware, electrical, manufacturing").
3. **Top up to the daily limit.** The **daily application limit** is the day's target and its
   cap. A run prepares at most "most applications per run", and never more than the limit
   minus what today already used: applications submitted today plus those that reached a
   later step today (waiting for approval, ready, submitting). A job that stops early
   (closed posting, unsupported form, low score after a fresh look, a CAPTCHA or question
   handed to you) does not use up the day, and nothing left waiting from an earlier day
   blocks today, so the next run picks another one. The limit is checked again at the
   moment of every submission. Days are UTC days (they start at 00:00 UTC).
4. **Prepare and submit.** The orchestrator tailors the resume and cover letter from
   verified facts only, fills the employer form, and in autonomous mode submits it. It stops
   and notifies you instead of guessing when it meets a CAPTCHA, a sign-in wall or a
   question it has no verified answer for.
5. **Track.** Confirmations are saved, uncertain submissions are verified before any
   retry, and the daily digest (08:00 UTC) summarizes the day.

## Switch it on (autonomous, 10 a day)

Server (`.env`, then `docker compose up -d --build`):

```
LIVE_SUBMISSION_ENABLED=true     # allows real employer hosts; see deployment.md §6
OPENAI_API_KEY=...               # better scoring and writing; works without it
DISCOVERY_INTERVAL_MINUTES=45
```

Keep the `worker` (it runs the browser too) and `beat` services running; the computer must stay on for the
schedule to run.

Dashboard:

1. **Preferences**: target titles, locations, work modes, minimum match score (e.g. 65),
   freshness (e.g. 3 days).
2. **Profile**: verify your resume facts and save answers to recurring questions (work
   authorization, sponsorship, self-identification). Unanswered required questions stop
   that application rather than being guessed.
3. **Automation**: mode **Authorized autonomous application**, daily application limit **10**,
   **Prepare applications for new top matches automatically** on, most per run **3 to 5**,
   **Approve generated documents without asking** on (needs your password).
4. Before the first run, record jobs you already applied to outside the app (the browser
   extension's **I submitted this** button) so they are never picked.
5. Many forms ask you to consent to the employer processing your application data. Save a
   reusable answer with the key `privacy_consent` and the answer `Yes` on your Profile page if
   you agree; without it those applications stop and ask you. Consent to marketing, texts or
   talent pools is never ticked for you.

**Pause all automation** on the Automation page stops everything at the next step.

## Keep me in the loop: phone alerts

Every step already shows on the dashboard (Applications, Agent activity, Notifications). To
hear about it on your phone without opening the app:

1. Install the free **ntfy** app (iPhone or Android).
2. In Job-Hunter, open **Preferences**, find **Phone alerts**, press **Make one** and then
   **Save topic**. Keep the long random name: anyone who knows a topic name on ntfy.sh can
   read it.
3. In the ntfy app, tap **+** and subscribe to the same topic name (the part after
   `ntfy.sh/`).
4. Press **Send test alert**. It should arrive within seconds.

From then on the worker pushes, within a minute of it happening:

- **Applied: <title> at <company>** for every submission, with its confirmation number;
- a loud alert when an application **needs you**: a CAPTCHA or sign-in, a question with no
  verified answer, an approval, a submission to confirm, or a form the site rejected;
- the **daily summary** (08:00 UTC), which names the jobs applied to and the ones waiting
  on you.

Choose which of these reach the phone under **Notifications → Phone alerts for**. Alerts carry
job titles, companies and a link into the app, never resume content, answers or contact
details. The topic URL and token are stored encrypted. A self-hosted or protected ntfy topic
works too: paste its https URL and access token. Tapping an alert opens the app at
`APP_BASE_URL`, so set that to an address your phone can reach if you want the links to open
from it.

## Supported application forms

| System | Found by the search | Submits on its own | Checked against |
|---|---|---|---|
| Greenhouse | yes (companies on your watchlist) | yes | its public form structure |
| Lever | yes (companies on your watchlist) | yes | a live Lever form (Dec 2026) |
| Ashby | yes (companies on your watchlist) | yes | a live Ashby form (Dec 2026) |
| Workable | yes (companies on your watchlist) | yes | a live Workable form (Dec 2026) |
| SmartRecruiters (two-step forms) | yes (companies on your watchlist) | yes | a live SmartRecruiters form (Dec 2026) |
| BambooHR | no: import through the extension | assisted only, until one supervised live submission works | its usual public structure, not yet a live form |
| Jobvite (multi-page forms) | no: import through the extension | assisted only, until one supervised live submission works | its usual public structure, not yet a live form |
| iCIMS | only guest forms on the employer's own page, in assisted mode | its usual structure |
| Workday, Oracle Taleo | no: they need a candidate account | |

Every system is tested end to end against a look-alike test site (`backend/mock_sites/
ats_families.py`). None has yet submitted to a real employer: watch the first live day.

The search finds Greenhouse, Lever, Ashby, SmartRecruiters and Workable jobs for the companies on your watchlist, and Adzuna
jobs when Adzuna keys are set. Adzuna listings link to Adzuna, not to the employer's form,
so the autopilot does not prepare them; open them from the Jobs page and apply with the
extension. Jobs on the other systems reach the autopilot when you import them with the
extension.

TheirStack (optional, keyed) adds jobs it collects from company career sites and job
sites. Create a free account at theirstack.com, put the API key in `THEIRSTACK_API_KEY`, and
add `theirstack` to `ENABLED_SOURCES`. Each job it returns costs one credit (the free plan
has 350 a month), so the search is rationed: one call every `THEIRSTACK_MIN_INTERVAL_HOURS`
(6), at most `THEIRSTACK_MONTHLY_CREDITS` (300) jobs a month, and each call asks only for
jobs found since the last one. Jobs whose link goes to a supported employer form can be
applied to like any other; the rest link out and are applied to by hand.

CAPTCHAs: invisible, score-based checks (invisible reCAPTCHA, invisible hCaptcha, Cloudflare
Turnstile when it shows nothing) are left to run as they do for anyone. When a site shows a
CAPTCHA a person must solve, before or after Submit, the agent stops, sends nothing more, and
asks you to finish that application. It never solves or bypasses one. Many sites challenge
automated browsers more often, so expect some applications to come back to you.

Account walls: Workday, Taleo and most iCIMS employers need you to sign in or create an
account. The agent never does either; those jobs are skipped in autonomous mode, and in
assisted mode they come to you with a note to apply yourself (the browser extension fills
the form in your own browser).

## Limits to know

- No adapter has submitted to a live employer yet. Watch the first day's submissions on
  the Applications page; the first CAPTCHA or account wall on a site shows up there as a
  request for you.
- If fewer than 10 recent jobs pass your rules on a given day, fewer than 10 go out. Widen
  titles, locations or the freshness window, or lower the minimum score.
