# Job-Hunter Autofill (Chrome extension)

Fills job applications in your own browser from your verified Job-Hunter profile, and attaches
a resume and cover letter tailored to that job. **It never submits.** You review the page and
click the employer's submit button yourself.

## What it does on an application page

1. Detects the application form (a resume upload or name/email/phone fields; sign-in forms are
   ignored).
2. Reads the job from the page (schema.org `JobPosting` data first, then the heading and the
   ATS URL) and finds it in Job-Hunter, or adds it to your jobs.
3. Reuses this job's tailored resume and cover letter, or asks Job-Hunter to generate them.
   They are built from your **verified** facts only, by the same agents and truthfulness checks
   as the dashboard. New documents are drafts until you approve them in the dashboard.
   This happens beside the filling: everything else on the form is filled at once, and the
   documents are attached when they are ready.
4. Fills each field from your profile or from an answer you saved and confirmed. Attaches the
   documents to the upload fields.
5. Answers common questions you have no saved answer for (setting, on by default):
   - "Why do you want to work here?", "Tell us about yourself": a short answer built from the
     job posting and your verified resume facts, quoted as they are. No AI, nothing invented.
   - Salary expectations: "Open to discussion" (or a "Negotiable" option). A field that needs a
     number is left for you. Start date: "Flexible" (or a matching option).
   - Voluntary self-identification (gender, race/ethnicity, veteran, disability): your answers
     from the popup's **My self-identification** section; otherwise the form's own "decline to
     answer" option.
6. Leaves everything else to you and outlines it in orange: questions it has no answer for
   (relocation, specific experience questions...), other sensitive questions, and CAPTCHAs. Passwords and hidden fields are never
   touched, and nothing you already typed is overwritten.
   You can answer those questions in the panel (see below), once for every later form.
7. Warns you if Job-Hunter already has this job as applied.
8. When you submit the form, records the application as applied (you can turn this off and use
   the **I submitted this** button instead).

Automatic filling stops while automation is paused in the dashboard. The **Fill this page now**
button in the toolbar popup still works, because you clicked it.

## The panel

**Match card.** The job's match score (the same one the dashboard shows), the skills from the
posting your profile shows, and the missing keywords. Click a missing keyword you do have and
confirm it: it is added to your verified skills, the score is updated, and **Update my resume**
makes a new version and attaches it. Nothing is added without that confirmation. A few
keywords the scoring does not know (Kafka, Azure, TestRail...) are listed too; they do not
change the score.

**On job postings.** A page that describes a job (schema.org `JobPosting` data) but has no form
gets a **Check my match** button. Nothing is read or sent before you click it. The button is not
offered on LinkedIn, Indeed, ZipRecruiter or Glassdoor, whose terms restrict extensions that
read their pages. The toolbar popup has the same button for any other page.

**Questions left for you.** Answer them in the panel, or on the page as usual (the panel picks
up what you typed), then click **Fill and remember**:

- The first answer to a common question (sponsorship, relocation...) goes in your answer
  profile and covers every wording of it. Any other question is remembered by its exact
  wording, at every employer.
- A yes/no question that may be worded the other way round ("Can you work *without*
  sponsorship?") is only ever remembered for that exact wording.
- **Start from my resume** drafts a long answer from the verified resume lines that fit the
  question, quoted as they are, for you to edit. It says so when nothing fits.
- Questions only you may answer (such as "is a bot filling this in?"), files and passwords have
  no box in the panel.

## Install

**From the zip** (no code checkout needed): download `job-hunter-autofill-<version>.zip`
(built by `npm run package`, and by every CI run as the `job-hunter-autofill` artifact),
unzip it somewhere permanent, then follow `INSTALL.txt` inside: `chrome://extensions` →
**Developer mode** → **Load unpacked** → the unzipped `job-hunter-autofill-<version>` folder.
To update, unzip the new version over it and click reload on the extension's card.

**From the repository:**

1. Start Job-Hunter (`docker compose up`, see the main README). The API must be reachable, by
   default at `http://localhost:8000`.
2. In Chrome, open `chrome://extensions`, turn on **Developer mode**, click **Load unpacked**
   and pick this `extension/` folder.
3. Click the Job-Hunter toolbar button, enter the server address and your Job-Hunter email and
   password, and sign in. If the server is not on localhost, Chrome asks for access to that
   address only.

Before the first application, in the dashboard: upload your resume and verify its facts, fill
in your profile (name, email, phone, links), and save answers to questions you get asked often
(work authorization, sponsorship, salary expectations...). The extension fills only what is
there.

## Settings (toolbar popup)

| Setting | Default | |
|---|---|---|
| Fill application forms as soon as I open them | on | Off: a small panel offers a **Fill** button instead |
| Prepare a tailored resume and cover letter for each job | on | Off: only documents that already exist for the job are attached |
| Attach tailored documents before I approve them | on | Off: only documents you approved in the dashboard are attached |
| Answer common questions generally | on | Off: those questions are left for you |
| Offer to check my match on job postings | on | Off: use the popup's button |
| Let AI rephrase documents | on | Off: deterministic documents, no LLM call |
| Record the application when I submit the form | on | |
| Replace answers already in the form | off | |

## Where it runs

On every website, including company career sites and application forms shown in a frame
(such as embedded Greenhouse boards). On each page it checks whether there is a job
application form: a resume upload with contact fields, three or more contact fields, or, on a
page whose address, title or heading speaks of a job or application, contact fields with
questions. Sign-in, search and newsletter forms are never treated as applications, and a form
with a password field is never filled.

Multi-step applications fill step by step, on their own, as long as filling on its own is on:

- When new questions appear on the same page (the next step, or a follow-up question), they
  are filled too.
- When the next step opens on a new page of the same site, it is filled for the same job with
  the same documents. A page that names another job (by its id in the address, or its title)
  starts a new application.
- Clicking **Next** or **Continue** is not counted as applying. Only the final submit is.

Calls to Job-Hunter that fail because the server was busy or the extension was waking up are
tried again, up to three times.

If a page is not recognised, open the application and click **Fill this page now** in the
toolbar popup.

The panel can be minimized (–) or dragged by its title bar, and it tucks itself away when you
click into a field it covers.

Custom dropdowns built as ARIA comboboxes, such as the react-select questions on Greenhouse's
newer boards, are opened and the matching option is clicked; the extension then checks that the
choice took. Options are read from the list that opens, never from other lists already on the
page (such as the phone field's country picker). Other custom widgets it cannot operate show up
in the panel as questions for you.

Pages that load in stages (server-rendered React, as on Greenhouse's newer boards) can swap the
whole form for an empty copy after it appears. The extension waits for the page to stop
changing before it fills, and for 90 seconds after a fill (longer while the page keeps
re-rendering) it puts back answers and documents the page cleared, and the panel if the page
removed it. Fields you changed yourself are never put back.

Self-identification answers are matched exactly: a saved "Male" never becomes "Cisgender male",
and "Asian" never becomes "South Asian". To prefer a more specific answer with a fallback, save
them in order separated by `|`, for example `South Asian | Asian`.

## Written questions

Open-ended questions with no saved answer ("Tell us about a time you improved a test
framework", "How do you approach mentoring?") are drafted from your verified resume: the
skills the question names that you verifiably have, and your most relevant bullets, quoted as
they are. Drafts are outlined in blue on the page and listed in the panel under **Drafted
answers: check before you submit**; the outline goes once you edit the text. A question your
verified facts do not cover (it names a tool no fact mentions, or nothing in your resume is
relevant) is left for you, with the reason. Nothing is invented.

## When a site refuses the submission

Some sites answer a submit with a message such as "We couldn't process your request. Please
access the application from a different browser and try again." The extension records an
application as applied only after the site has taken it: a submit is kept as pending, and
recorded a few seconds later (or on the confirmation page) unless the page shows a refusal.
When it does, nothing is recorded and the panel says what the site said. The extension does
not change how the browser identifies itself and does not touch the site's own checks: it
runs in Chrome's isolated extension context, makes no requests from the page, changes no
headers, and never clicks Submit.

## Security notes

- The extension talks only to your Job-Hunter server, from its service worker. Pages never see
  your tokens.
- Sign-in returns a short-lived access token and a rotating refresh token, kept in
  `chrome.storage.local`. Reusing an old refresh token revokes the whole session. **Sign out**
  revokes it on the server.
- Document downloads are limited to Job-Hunter's own resume and cover letter paths.
- The audit log records each fill with the page's host and counts of fields, never the values.

## Development

```bash
cd extension
npm ci
npm run check   # syntax check of every script
npm test        # unit tests (jsdom): form reading, filling, the panel, API client
npm run package # dist/job-hunter-autofill-<version>.zip, ready to install
```

End-to-end test in a real Chromium against a running API (:8000) and mock ATS (:8100):

```bash
cd backend && uv run python ../e2e/extension_e2e.py --shots /tmp/shots
# or against an unzipped package: EXTENSION_DIR=/path/to/job-hunter-autofill-<version> ...
```

Layout:

```
manifest.json              Manifest V3
src/background/api.js      API client (tokens, refresh, errors); also loaded by Node tests
src/background/service-worker.js   message handlers; the only code that calls the API
src/content/formkit.js     read the form and the job, fill values, attach files (pure DOM)
src/content/panel.js       the on-page panel (shadow DOM)
src/content/content.js     detection and the fill flow
src/popup/                 sign-in and settings
test/                      Node unit tests and HTML fixtures
```
