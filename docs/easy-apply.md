# Easy apply

Open Job-Hunter and the first page is **Jobs for you**: every open job found for you, with
**Apply** on each. On a new account, type a job title and jobs show up.

1. **Pick.** Jobs inside your rules come first, best match on top. Tap **Apply** on one, or tick
   several (up to 20 at a time).
2. **Wait, or don't.** The agents tailor a resume and cover letter to each job from your verified
   facts and fill in the employer's form. You can close the page.
3. **Answer once.** A form question with no saved answer shows up under **Applications**. Your
   answer is kept for every later form.
4. **Check and send.** Answers, resume and cover letter are on one screen. **Send application**
   submits exactly that form, then opens the next one.

Each job says up front whether the agents can do it. Sites that need an account (Workday, Taleo)
or an unsupported form get **Apply on their site** instead, and one tap tracks it afterwards.

## Jobs outside your rules

Below the matches are other jobs with your titles, up to 30 days old, newest first. Each says when
it was posted and which rule it misses, such as "Posted 12 days ago, your limit is 4".

- The autopilot never picks them. You can apply to one yourself.
- They always wait for **Send**, in every mode. So does any job you chose to check first. That
  promise is stored with the application, so trying again or answering a question keeps it.
- Scores and reasons are worked out again when you change your resume facts or preferences.

## What Apply allows

| Mode (Automation page) | After you tap Apply |
|---|---|
| Research only | Nothing. The page offers to turn on assisted applications. |
| Assisted | The form is filled and waits for **Send application**. |
| Autonomous | The same: tapping Apply does not approve documents you have not seen. |
| Autonomous with automatic document approval | It is also sent, without another check, unless the job is outside your rules or you chose to check first. |

- Filling the form attaches your resume to it, and some sites upload a file as soon as it is
  attached. The application itself is only submitted when you tap Send.
- Send is tied to the preview you were looking at. If the form or your answers changed since, it
  is not sent and you are asked to check again.
- The daily limit, the pause button, and the rules on CAPTCHAs and duplicates all still apply.

## On your phone

Job-Hunter runs on your computer, so the phone needs a private way to reach it, and the computer
must be on. [Tailscale](https://tailscale.com/docs/features/tailscale-serve) gives it an HTTPS
address that only your own devices can open:

1. Install Tailscale on the computer and the phone, and sign in to the same account on both.
2. On the computer run `tailscale serve --bg 3000`. If asked, follow its link to allow HTTPS. It
   prints an address like `https://my-pc.my-network.ts.net`.
3. Open that address on the phone and sign in.
4. On an iPhone: Share, then **Add to Home Screen**. It then opens like an app.

Set `APP_BASE_URL` in `.env` to that address too, so phone alerts open the right page. Do not use
Tailscale Funnel or a router port forward: those put your dashboard on the public internet.
