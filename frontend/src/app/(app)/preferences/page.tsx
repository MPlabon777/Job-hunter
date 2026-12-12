"use client";

import { useEffect, useState } from "react";
import { Badge, Card, Empty, ErrorBox, Loading, Notice, PageHead } from "@/components/ui";
import { useAction, useApi } from "@/components/useApi";
import { api } from "@/lib/api";
import { humanize, toList } from "@/lib/format";
import type { NotificationSettings, Preferences, WatchCompany } from "@/lib/types";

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
const DEFAULT_NOTE: NotificationSettings = {
  email_enabled: false, email_types: ["approval_needed", "applied", "submission_uncertain", "digest"], digest: "daily",
};

const WEIGHTS = ["skills", "experience", "responsibilities", "education", "location", "industry"];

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
    setText(Object.fromEntries(LISTS.map(([k]) => [k, (prefs.data![k] as string[]).join(", ")])));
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
      notification_settings: note,
      score_weights: Object.fromEntries(WEIGHTS.map((k) => [k, Math.round((p.score_weights[k] / weightSum) * 1e6) / 1e6])),
    });
    // Rounding can leave the sum a hair off 1.0; put the remainder on skills.
    const w = body.score_weights as Record<string, number>;
    w.skills = Math.round((w.skills + 1 - WEIGHTS.reduce((s, k) => s + w[k], 0)) * 1e6) / 1e6;
    const r = await action.run(() => api<Preferences>("/preferences", { method: "PUT", body }));
    if (r) { prefs.setData(r); setSaved(true); setTimeout(() => setSaved(false), 2500); }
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
            <fieldset disabled={!note.email_enabled}><legend>Email me about</legend>
              {EMAIL_TYPES.map(([k, label]) => (
                <label key={k} className="check"><input type="checkbox" checked={note.email_types.includes(k)}
                  onChange={() => setNote({ ...note, email_types: note.email_types.includes(k) ? note.email_types.filter((x) => x !== k) : [...note.email_types, k] })} /> {label}</label>
              ))}
            </fieldset>
          </div>
        </Card>
        <ErrorBox error={action.error} />
        <div className="row gap-s"><button className="btn btn-primary" disabled={action.busy || weightSum === 0}>Save preferences</button>
          {saved && <span className="muted small">Saved. New searches use these settings.</span>}</div>
      </form>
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
          <option value="greenhouse">Greenhouse</option><option value="lever">Lever</option>
        </select>
        <input required pattern="[A-Za-z0-9_-]{1,100}" placeholder="Board token (from the board URL)" value={form.board_token} onChange={(e) => setForm({ ...form, board_token: e.target.value })} />
        <button className="btn btn-s">Add</button>
      </form>
    </Card>
  );
}
