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
   - in autonomous mode, only jobs whose form has a supported adapter (Greenhouse today).
3. **Top up to the daily limit.** The **daily application limit** is the day's target and its
   cap. A run prepares at most "most applications per run", and never more than the limit
   minus what today already used: applications submitted today plus those still on their
   way. A job that stops early (closed posting, unsupported form, low score after a fresh
   look) does not use up the day, so the next run picks another one. The limit is checked
   again at the moment of every submission.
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

**Pause all automation** on the Automation page stops everything at the next step.

## Limits to know

- Only Greenhouse forms are submitted automatically today. Lever, Ashby and other ATSs
  are found and scored, but in autonomous mode they are skipped; in assisted mode they are
  prepared and you apply with the browser extension.
- The Greenhouse adapter has not yet been run against live Greenhouse boards. Watch the
  first day's submissions on the Applications page.
- If fewer than 10 recent jobs pass your rules on a given day, fewer than 10 go out. Widen
  titles, locations or the freshness window, or lower the minimum score.
