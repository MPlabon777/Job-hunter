"use client";

import { useEffect, useState } from "react";
import { TonePicker } from "@/components/choices";
import { Badge, Card, Empty, ErrorBox, Loading, Notice, PageHead } from "@/components/ui";
import { useAction, useApi } from "@/components/useApi";
import { api } from "@/lib/api";
import { humanize, toList } from "@/lib/format";
import type { NotificationSettings, Preferences, PushSettings, WatchCompany } from "@/lib/types";

const LISTS: [keyof Preferences, string, string][] = [
  ["target_titles", "Target job titles", "SDET, QA Automation Engineer"],
  ["related_titles", "Related titles to include", "Software Engineer in Test"],
  ["locations", "Locations", "Remote, New York, NY"],
  ["preferred_industries", "Preferred industries", "fintech, healthcare"],
  ["excluded_companies", "Never show these companies", ""],
  ["excluded_industries", "Excluded industries", ""],
];
const WORK_MODES = ["remote", "hybrid", "onsite"];
const EMPLOYMENT = ["full_time", "part_time", "contract", "temporary", "internship"];
const EMAIL_TYPES: [string, string][] = [
  ["approval_needed", "Approvals needed"], ["applied", "Applications submitted"],
  ["submission_uncertain", "Submissions to confirm"], ["new_matches", "New matching jobs"],
  ["digest", "Digests"], ["follow_up", "Follow-up reminders"],
];
const PUSH_TYPES: [string, string][] = [
  ["applied", "Every application submitted"], ["application_failed", "Submissions a site rejected"],
  ["manual_action_needed", "A CAPTCHA or sign-in needs you"], ["questions_needed", "Questions only you can answer"],
  ["approval_needed", "Approvals needed"], ["submission_uncertain", "Submissions to confirm"],
  ["digest", "Daily summary"], ["new_matches", "New matching jobs"],
];
const DEFAULT_NOTE: NotificationSettings = {
  email_enabled: false, email_types: ["approval_needed", "applied", "submission_uncertain", "digest"], digest: "daily",
  push_types: ["applied", "application_failed", "approval_needed", "manual_action_needed", "questions_needed", "submission_uncertain", "digest"],
  interview_reminders: true,
};

const WEIGHTS = ["skills", "experience", "responsibilities", "education", "location", "industry"];

function randomTopic(): string {
  const bytes = new Uint8Array(9);
  crypto.getRandomValues(bytes);
  return "https://ntfy.sh/jobhunter-" + Array.from(bytes, (b) => b.toString(36).padStart(2, "0")).join("");
}

/** Phone alerts through the free ntfy app: every submission, anything that needs you, the daily summary. */
function PhoneAlerts() {
  const state = useApi<PushSettings>("/notifications/push");
  const action = useAction();
  const [url, setUrl] = useState("");
  const [token, setToken] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  if (state.error) return <ErrorBox error={state.error} />;
  if (!state.data) return <Loading />;
  const s = state.data;
  const save = async () => {
    setMsg(null);
    const r = await action.run(() => api<PushSettings>("/notifications/push", { method: "PUT", body: { url, token: token || null } }));
    if (r) { state.setData(r); setUrl(""); setToken(""); setMsg("Saved. Send a test alert to check your phone."); }
  };
  const test = async () => {
    setMsg(null);
    const r = await action.run(() => api<{ sent: boolean }>("/notifications/push/test", { method: "POST" }));
    if (r) setMsg("Test alert sent. It should be on your phone now.");
  };
  const clear = async () => {
    const r = await action.run(() => api<PushSettings>("/notifications/push", { method: "DELETE" }));
    if (r) { state.setData(r); setMsg("Phone alerts are off."); }
  };
  return (
    <Card title="Phone alerts" actions={s.configured ? <Badge tone="good">On</Badge> : <Badge>Off</Badge>}>
      <p className="small muted">
        Get a push on your phone each time an application goes out, whenever one needs you (a CAPTCHA, a
        question, an approval), and the daily summary. Install the free <a href="https://ntfy.sh" target="_blank" rel="noreferrer">ntfy</a> app,
        subscribe to the topic below, then save it here. Anyone who knows a topic name on ntfy.sh can read it,
        so keep the long random name. Alerts carry job titles and companies only.
      </p>
      {s.configured && <Notice>Sending to a topic on <strong>{s.host}</strong>{s.protected ? " with an access token" : ""}.</Notice>}
      <div className="form-grid">
        <label>ntfy topic URL<div className="row gap-s">
          <input value={url} placeholder="https://ntfy.sh/your-topic" onChange={(e) => setUrl(e.target.value)} />
          <button type="button" className="btn" onClick={() => setUrl(randomTopic())}>Make one</button>
        </div></label>
        <label>Access token (only for a protected topic)<input type="password" autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)} /></label>
      </div>
      <ErrorBox error={action.error} />
      <div className="row gap-s">
        <button type="button" className="btn btn-primary" disabled={action.busy || !url} onClick={save}>{s.configured ? "Replace topic" : "Save topic"}</button>
        <button type="button" className="btn" disabled={action.busy || !s.configured} onClick={test}>Send test alert</button>
        {s.configured && <button type="button" className="btn" disabled={action.busy} onClick={clear}>Turn off</button>}
        {msg && <span className="muted small">{msg}</span>}
      </div>
    </Card>
  );
}

export default function PreferencesPage() {
  const prefs = useApi<Preferences>("/preferences");
  const action = useAction();
  const [text, setText] = useState<Record<string, string>>({});
  const [p, setP] = useState<Preferences | null>(null);
  const [saved, setSaved] = useState(false);
  const [note, setNote] = useState<NotificationSettings>(DEFAULT_NOTE);

  useEffect(() => {
    if (!prefs.data) return;
    setP(prefs.data);
    setNote({ ...DEFAULT_NOTE, ...(prefs.data.notification_settings as Partial<NotificationSettings>) });
    setText({ ...Object.fromEntries(LISTS.map(([k]) => [k, (prefs.data![k] as string[]).join(", ")])),
      excluded_title_words: (prefs.data.excluded_title_words ?? []).join(", ") });
  }, [prefs.data]);

  if (prefs.error) return <ErrorBox error={prefs.error} />;
  if (!p) return <Loading />;
  const weightSum = WEIGHTS.reduce((s, k) => s + (p.score_weights[k] ?? 0), 0);

  const toggle = (key: "work_modes" | "employment_types", v: string) =>
    setP({ ...p, [key]: p[key].includes(v) ? p[key].filter((x) => x !== v) : [...p[key], v] });

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    const body: Record<string, unknown> = Object.fromEntries(LISTS.map(([k]) => [k, toList(text[k] ?? "")]));
    Object.assign(body, {
      work_modes: p.work_modes, employment_types: p.employment_types, seniority: p.seniority || null,
      min_salary: p.min_salary ? Number(p.min_salary) : null, salary_currency: p.salary_currency,
      min_match_score: Number(p.min_match_score), freshness_days: Number(p.freshness_days),
      us_jobs_only: p.us_jobs_only, require_posting_date: p.require_posting_date,
      excluded_title_words: toList(text.excluded_title_words ?? ""),
      notification_settings: note, cover_letter_tone: p.cover_letter_tone,
      score_weights: Object.fromEntries(WEIGHTS.map((k) => [k, Math.round((p.score_weights[k] / weightSum) * 1e6) / 1e6])),
    });
    // Rounding can leave the sum a hair off 1.0; put the remainder on skills.
    const w = body.score_weights as Record<string, number>;
    w.skills = Math.round((w.skills + 1 - WEIGHTS.reduce((s, k) => s + w[k], 0)) * 1e6) / 1e6;
    const r = await action.run(() => api<Preferences>("/preferences", { method: "PUT", body }));
    if (r) { prefs.setData(r); setSaved(true); setTimeout(() => setSaved(false), 15_000); }
  };

  return (
    <>
      <PageHead title="Job preferences" sub="What to search for, what to rule out, and how matches are scored." />
      <form onSubmit={save}>
        <Card title="Search">
          <div className="form-grid">
            {LISTS.map(([k, label, ph]) => (
              <label key={k}>{label}<input placeholder={ph} value={text[k] ?? ""} onChange={(e) => setText({ ...text, [k]: e.target.value })} /></label>
            ))}
            <fieldset><legend>Work mode</legend>
              {WORK_MODES.map((m) => <label key={m} className="check"><input type="checkbox" checked={p.work_modes.includes(m)} onChange={() => toggle("work_modes", m)} /> {humanize(m)}</label>)}
            </fieldset>
            <fieldset><legend>Employment type</legend>
              {EMPLOYMENT.map((m) => <label key={m} className="check"><input type="checkbox" checked={p.employment_types.includes(m)} onChange={() => toggle("employment_types", m)} /> {humanize(m)}</label>)}
            </fieldset>
            <label>Seniority<input value={p.seniority ?? ""} placeholder="senior" onChange={(e) => setP({ ...p, seniority: e.target.value })} /></label>
            <label>Minimum salary<div className="row gap-s">
              <input type="number" min={0} value={p.min_salary ?? ""} onChange={(e) => setP({ ...p, min_salary: e.target.value })} />
              <input className="w-s" maxLength={3} value={p.salary_currency} onChange={(e) => setP({ ...p, salary_currency: e.target.value.toUpperCase() })} />
            </div></label>
            <label>Only jobs posted within (days)<input type="number" min={1} max={60} value={p.freshness_days} onChange={(e) => setP({ ...p, freshness_days: Number(e.target.value) })} /></label>
            <label>Minimum match score to prepare applications<input type="number" min={0} max={100} value={p.min_match_score} onChange={(e) => setP({ ...p, min_match_score: Number(e.target.value) })} /></label>
          </div>
        </Card>
        <Card title="Strict rules for applying on its own">
          <p className="small muted">These decide which jobs the autopilot may apply to without asking. Matching scores still rank them.</p>
          <div className="form-grid">
            <label className="check"><input type="checkbox" checked={p.us_jobs_only} onChange={(e) => setP({ ...p, us_jobs_only: e.target.checked })} /> Only jobs located in the US or US-remote (a plain &quot;Remote&quot; does not count)</label>
            <label className="check"><input type="checkbox" checked={p.require_posting_date} onChange={(e) => setP({ ...p, require_posting_date: e.target.checked })} /> Only jobs with a real posting date inside the window (skip undated jobs)</label>
            <label>Skip titles containing<input placeholder="hardware, electrical, manufacturing" value={text.excluded_title_words ?? ""} onChange={(e) => setText({ ...text, excluded_title_words: e.target.value })} /></label>
          </div>
        </Card>
        <Card title="Cover letters">
          <label>Tone<TonePicker value={p.cover_letter_tone} onChange={(t) => setP({ ...p, cover_letter_tone: t })} /></label>
          <p className="small muted">Used for every new letter, including Easy apply. The facts in it stay the same.</p>
        </Card>
        <Card title="Scoring weights">
          <p className="small muted">How much each criterion counts. Values are normalized to 100%.</p>
          <div className="weights">
            {WEIGHTS.map((k) => (
              <label key={k} className="weight">
                <span>{humanize(k)}</span>
                <input type="range" min={0} max={1} step={0.05} value={p.score_weights[k] ?? 0}
                  onChange={(e) => setP({ ...p, score_weights: { ...p.score_weights, [k]: Number(e.target.value) } })} />
                <span className="muted small">{weightSum > 0 ? Math.round(((p.score_weights[k] ?? 0) / weightSum) * 100) : 0}%</span>
              </label>
            ))}
          </div>
        </Card>
        <Card title="Notifications">
          <p className="small muted">Notifications always appear in the app. Email repeats only titles, counts and links, never resume content or answers.</p>
          <div className="form-grid">
            <label>Digest<select value={note.digest} onChange={(e) => setNote({ ...note, digest: e.target.value as NotificationSettings["digest"] })}>
              <option value="daily">Daily</option><option value="weekly">Weekly (Mondays)</option><option value="off">Off</option>
            </select></label>
            <label className="check"><input type="checkbox" checked={note.email_enabled} onChange={(e) => setNote({ ...note, email_enabled: e.target.checked })} /> Also send by email</label>
            <label className="check"><input type="checkbox" checked={note.interview_reminders} onChange={(e) => setNote({ ...note, interview_reminders: e.target.checked })} /> Remind me the day before an interview</label>
            <fieldset disabled={!note.email_enabled}><legend>Email me about</legend>
              {EMAIL_TYPES.map(([k, label]) => (
                <label key={k} className="check"><input type="checkbox" checked={note.email_types.includes(k)}
                  onChange={() => setNote({ ...note, email_types: note.email_types.includes(k) ? note.email_types.filter((x) => x !== k) : [...note.email_types, k] })} /> {label}</label>
              ))}
            </fieldset>
            <fieldset><legend>Phone alerts for</legend>
              {PUSH_TYPES.map(([k, label]) => (
                <label key={k} className="check"><input type="checkbox" checked={note.push_types.includes(k)}
                  onChange={() => setNote({ ...note, push_types: note.push_types.includes(k) ? note.push_types.filter((x) => x !== k) : [...note.push_types, k] })} /> {label}</label>
              ))}
            </fieldset>
          </div>
        </Card>
        <ErrorBox error={action.error} />
        <div className="row gap-s"><button className="btn btn-primary" disabled={action.busy || weightSum === 0}>Save preferences</button>
          {saved && <span role="status"><strong>Saved.</strong> <a href="/">See your jobs</a></span>}</div>
      </form>
      <PhoneAlerts />
      <Watchlist />
    </>
  );
}

function Watchlist() {
  const list = useApi<WatchCompany[]>("/watchlist");
  const action = useAction();
  const [form, setForm] = useState({ name: "", ats_type: "greenhouse", board_token: "" });
  const [msg, setMsg] = useState<string | null>(null);

  const add = async (e: React.FormEvent) => {
    e.preventDefault();
    const r = await action.run(() => api("/watchlist", { body: form }));
    if (r) { setForm({ ...form, name: "", board_token: "" }); await list.reload(); }
  };
  const seed = async () => {
    const r = await action.run(() => api<Record<string, number>>("/watchlist/seed", { method: "POST" }));
    if (r) { setMsg(`Added ${r.added ?? 0} suggested companies.`); await list.reload(); }
  };
  return (
    <Card title="Employer career boards" actions={<button className="btn btn-s" onClick={() => void seed()}>Add suggested companies</button>}>
      <p className="small muted">Companies whose public Greenhouse or Lever boards are searched directly. Boards that no longer exist are marked invalid and skipped.</p>
      <ErrorBox error={action.error ?? list.error} />
      {msg && <Notice>{msg}</Notice>}
      {!list.data?.length ? <Empty title="No companies yet" /> : (
        <div className="tags">
          {list.data.map((c) => (
            <span key={c.id} className="tag tag-lg">
              {c.name} <span className="muted">({c.ats_type})</span>
              {c.board_status === "invalid" && <Badge tone="low">invalid</Badge>}
              <button className="link" aria-label={`Remove ${c.name}`} onClick={() => void action.run(async () => { await api(`/watchlist/${c.id}`, { method: "DELETE" }); await list.reload(); })}>×</button>
            </span>
          ))}
        </div>
      )}
      <form className="row gap-s wrap" onSubmit={add}>
        <input required placeholder="Company name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
        <select value={form.ats_type} aria-label="Board type" onChange={(e) => setForm({ ...form, ats_type: e.target.value })}>
          <option value="greenhouse">Greenhouse</option><option value="lever">Lever</option><option value="ashby">Ashby</option><option value="smartrecruiters">SmartRecruiters</option><option value="workable">Workable</option>
        </select>
        <input required pattern="[A-Za-z0-9_-]{1,100}" placeholder="Board token (from the board URL)" value={form.board_token} onChange={(e) => setForm({ ...form, board_token: e.target.value })} />
        <button className="btn btn-s">Add</button>
      </form>
    </Card>
  );
}
