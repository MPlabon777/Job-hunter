"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { useAuth } from "@/components/auth";
import { Badge, Card, Empty, ErrorBox, Loading, Notice, PageHead } from "@/components/ui";
import { useAction, useApi } from "@/components/useApi";
import { api, download } from "@/lib/api";
import { dateTime, factText, humanize, scoreTone, toList } from "@/lib/format";
import type { Fact, ParseSummary, Profile, Resume, ResumeScore } from "@/lib/types";

const KIND_LABELS: Record<string, string> = {
  job: "Jobs", bullet: "Experience bullets", skill: "Skills", project: "Projects", education: "Education",
  certification: "Certifications", language: "Languages", summary: "Summary", metric: "Metrics", contact: "Contact details",
};
const KIND_ORDER = ["job", "bullet", "skill", "project", "education", "certification", "language", "summary", "metric", "contact"];
const PROFILE_FIELDS: [keyof Profile, string][] = [
  ["first_name", "First name"], ["last_name", "Last name"], ["headline", "Headline"],
  ["contact_email", "Contact email"], ["phone", "Phone"], ["location", "Location"],
  ["linkedin_url", "LinkedIn URL"], ["portfolio_url", "Portfolio URL"],
];

export default function ProfilePage() {
  return (
    <>
      <PageHead title="Profile & resume" sub="Agents use only facts you have verified. Nothing else ever goes into a resume, letter or application." />
      <ResumesSection />
      <ScoreSection />
      <FactsSection />
      <ProfileSection />
      <AnswersSection />
      <AccountSection />
    </>
  );
}

/** Tell the other sections (facts, score) that the profile changed. */
const changed = () => window.dispatchEvent(new Event("facts-changed"));

function ScoreSection() {
  const score = useApi<ResumeScore>("/profile/score");
  const reload = score.reload;
  useEffect(() => {
    const h = () => void reload();
    window.addEventListener("facts-changed", h);
    return () => window.removeEventListener("facts-changed", h);
  }, [reload]);
  const s = score.data;
  if (s && s.score === 0) return null;  // nothing to score yet
  if (!s) return score.error ? <ErrorBox error={score.error} /> : null;
  const todo = s.items.filter((i) => i.tip).sort((a, b) => (b.max_points - b.points) - (a.max_points - a.points));
  const missing = s.demand.filter((d) => !d.have);
  return (
    <Card title="Resume score" actions={<Link className="btn btn-s" href="/profile/build">Add a job or skills</Link>}>
      <div className="row gap-m">
        <span className={`score score-big score-${scoreTone(s.score)}`}>{s.score}</span>
        <p className="grow">{todo.length ? "Out of 100. These changes would raise it most:" : "Out of 100. Nothing left to fix."}</p>
      </div>
      <ul className="score-items">
        {todo.slice(0, 5).map((i) => (
          <li key={i.key}>
            <div className="row between"><strong>{i.label}</strong><span className="muted small">{i.points} of {i.max_points}</span></div>
            <div className="small">{i.tip}</div>
            {i.examples.length > 0 && <ul className="small muted">{i.examples.map((e) => <li key={e}>{e}</li>)}</ul>}
          </li>
        ))}
      </ul>
      {s.demand.length > 0 && (
        <div>
          <strong className="small">Most asked for in your {s.jobs_compared} matching jobs</strong>
          <div className="tags">{s.demand.map((d) => <span key={d.skill} className={d.have ? "tag tag-have" : "tag"}>{d.have ? "✓ " : ""}{d.skill} {d.percent}%</span>)}</div>
          {missing.length > 0 && <p className="small muted">A tick means your profile shows it. Add a missing one only if you have really used it.</p>}
        </div>
      )}
    </Card>
  );
}

function ResumesSection() {
  const resumes = useApi<Resume[]>("/resumes");
  const action = useAction();
  const [summary, setSummary] = useState<ParseSummary | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const upload = async (file: File) => {
    const form = new FormData();
    form.append("file", file);
    const r = await action.run(async () => {
      const resume = await api<Resume>("/resumes", { form });
      return api<ParseSummary>(`/resumes/${resume.id}/parse`, { method: "POST" });
    });
    if (r) setSummary(r);
    await resumes.reload();
    window.dispatchEvent(new Event("facts-changed"));
    if (fileRef.current) fileRef.current.value = "";
  };
  const remove = async (r: Resume) => {
    if (!window.confirm(`Delete ${r.filename}? Verified facts stay in your profile.`)) return;
    await action.run(() => api(`/resumes/${r.id}`, { method: "DELETE" }));
    await resumes.reload();
  };

  return (
    <Card title="Resumes" actions={<label className="btn btn-primary btn-s">
      {action.busy ? "Uploading…" : "Upload resume"}
      <input ref={fileRef} type="file" hidden accept=".pdf,.docx,.txt"
        onChange={(e) => e.target.files?.[0] && void upload(e.target.files[0])} />
    </label>}>
      <p className="small muted">PDF, DOCX or TXT, up to 10 MB. Stored encrypted. The original file is never modified.</p>
      <ErrorBox error={action.error ?? resumes.error} />
      {summary && (
        <Notice>Found {summary.facts_created} facts ({Object.entries(summary.facts_by_kind).map(([k, v]) => `${v} ${k}`).join(", ")}).
          {summary.unparsed_lines > 0 && ` ${summary.unparsed_lines} lines could not be classified.`} Review them below.</Notice>
      )}
      {!resumes.data?.length ? <Empty title="No resume uploaded">Upload one, or <Link href="/profile/build">build one from scratch</Link>. LinkedIn also works: open your LinkedIn profile, choose More, then Save to PDF, and upload that file.</Empty> : (
        <table className="table table-stack">
          <tbody>
            {resumes.data.map((r) => (
              <tr key={r.id}>
                <td>{r.filename}</td>
                <td className="muted">{Math.round(r.size_bytes / 1024)} KB</td>
                <td className="muted">{dateTime(r.created_at)}</td>
                <td>{r.parse_error ? <Badge tone="low">Parse failed</Badge> : r.parsed_at ? <Badge tone="good">Parsed</Badge> : <Badge>Not parsed</Badge>}</td>
                <td className="row gap-s">
                  <button className="btn btn-s btn-ghost" onClick={() => void download(`/resumes/${r.id}/download`, r.filename)}>Download</button>
                  <button className="btn btn-s btn-ghost" onClick={() => void action.run(async () => { setSummary(await api<ParseSummary>(`/resumes/${r.id}/parse`, { method: "POST" })); window.dispatchEvent(new Event("facts-changed")); })}>Re-parse</button>
                  <button className="btn btn-s btn-ghost" onClick={() => void remove(r)}>Delete</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

function FactsSection() {
  const facts = useApi<Fact[]>("/profile/facts");
  const action = useAction();
  const [filter, setFilter] = useState<"all" | "extracted" | "verified" | "rejected">("all");
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [newSkill, setNewSkill] = useState("");

  useEffect(() => {
    const h = () => void facts.reload();
    window.addEventListener("facts-changed", h);
    return () => window.removeEventListener("facts-changed", h);
  }, [facts]);

  const grouped = useMemo(() => {
    const out: Record<string, Fact[]> = {};
    for (const f of facts.data ?? []) {
      if (filter !== "all" && f.status !== filter) continue;
      (out[f.kind] ??= []).push(f);
    }
    return out;
  }, [facts.data, filter]);
  const counts = useMemo(() => {
    const c = { extracted: 0, verified: 0, rejected: 0 };
    for (const f of facts.data ?? []) c[f.status]++;
    return c;
  }, [facts.data]);

  const patch = async (f: Fact, body: Record<string, unknown>) => {
    const r = await action.run(() => api<Fact>(`/profile/facts/${f.id}`, { method: "PATCH", body }));
    if (r) { facts.setData((facts.data ?? []).map((x) => (x.id === r.id ? r : x))); changed(); }
  };
  const saveEdit = async (f: Fact) => {
    const payload = { ...f.payload };
    if (f.kind === "skill") payload.items = toList(draft);
    else payload.text = draft;
    await patch(f, { payload });
    setEditing(null);
  };
  const editable = (f: Fact) => ["bullet", "summary", "skill"].includes(f.kind);
  const addSkill = async () => {
    const items = toList(newSkill);
    if (!items.length) return;
    await action.run(() => api("/profile/facts", { body: { kind: "skill", payload: { category: "Added by me", items } } }));
    setNewSkill("");
    changed();
  };

  return (
    <Card title="Resume facts" actions={<>
      <select value={filter} aria-label="Filter facts" onChange={(e) => setFilter(e.target.value as typeof filter)}>
        <option value="all">All ({facts.data?.length ?? 0})</option>
        <option value="extracted">To review ({counts.extracted})</option>
        <option value="verified">Verified ({counts.verified})</option>
        <option value="rejected">Rejected ({counts.rejected})</option>
      </select>
      {counts.extracted > 0 && <button className="btn btn-s btn-primary" disabled={action.busy}
        onClick={() => void action.run(async () => { await api("/profile/facts/verify-all", { method: "POST" }); changed(); })}>
        Verify all {counts.extracted} remaining</button>}
    </>}>
      <p className="small muted">Check each fact against your real history. Correct anything wrong; corrections count as verified. Reject anything that is not true.</p>
      {counts.verified > 0 && counts.extracted === 0 && <Notice tone="good">All checked. Your job scores now use these facts. <Link href="/">See your jobs</Link></Notice>}
      <ErrorBox error={action.error ?? facts.error} />
      {facts.loading && !facts.data ? <Loading /> : !facts.data?.length ? <Empty title="No facts yet">Upload a resume to extract them.</Empty> : (
        KIND_ORDER.filter((k) => grouped[k]?.length).map((k) => (
          <div key={k} className="fact-group">
            <h3>{KIND_LABELS[k] ?? humanize(k)} <span className="muted">({grouped[k].length})</span></h3>
            <ul className="facts">
              {grouped[k].map((f) => (
                <li key={f.id} className={`fact fact-${f.status}`}>
                  {editing === f.id ? (
                    <div className="stack grow">
                      <textarea rows={2} value={draft} onChange={(e) => setDraft(e.target.value)} />
                      <div className="row gap-s">
                        <button className="btn btn-s btn-primary" onClick={() => void saveEdit(f)}>Save</button>
                        <button className="btn btn-s" onClick={() => setEditing(null)}>Cancel</button>
                      </div>
                    </div>
                  ) : <span className="grow">{factText(f.kind, f.payload)}</span>}
                  {editing !== f.id && (
                    <span className="row gap-s nowrap">
                      <Badge tone={f.status === "verified" ? "good" : f.status === "rejected" ? "low" : "ok"}>{f.status === "extracted" ? "to review" : f.status}</Badge>
                      {f.status !== "verified" && <button className="btn btn-s" onClick={() => void patch(f, { status: "verified" })}>Verify</button>}
                      {f.status !== "rejected" && <button className="btn btn-s btn-ghost" onClick={() => void patch(f, { status: "rejected" })}>Reject</button>}
                      {editable(f) && <button className="btn btn-s btn-ghost" onClick={() => {
                        setEditing(f.id);
                        setDraft(f.kind === "skill" ? ((f.payload.items as string[]) ?? []).join(", ") : String(f.payload.text ?? ""));
                      }}>Edit</button>}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          </div>
        ))
      )}
      <div className="row gap-s">
        <input placeholder="Add skills missing from your resume (comma separated)" value={newSkill} onChange={(e) => setNewSkill(e.target.value)} />
        <button className="btn btn-s" onClick={() => void addSkill()}>Add</button>
      </div>
    </Card>
  );
}

function ProfileSection() {
  const profile = useApi<Profile>("/profile");
  const action = useAction();
  const [form, setForm] = useState<Partial<Profile>>({});
  const [saved, setSaved] = useState(false);
  const [edited, setEdited] = useState(false);
  useEffect(() => { if (profile.data) setForm(profile.data); }, [profile.data]);
  // A resume upload fills in empty fields. What is being typed is never replaced.
  const reload = profile.reload;
  useEffect(() => {
    const h = () => { if (!edited) void reload(); };
    window.addEventListener("facts-changed", h);
    return () => window.removeEventListener("facts-changed", h);
  }, [edited, reload]);

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    const body: Record<string, string | null> = {};
    for (const [key] of PROFILE_FIELDS) body[key] = (form[key] as string) || null;
    body.summary = form.summary || null;
    const r = await action.run(() => api<Profile>("/profile", { method: "PATCH", body }));
    if (r) { profile.setData(r); setEdited(false); changed(); setSaved(true); setTimeout(() => setSaved(false), 2500); }
  };

  return (
    <Card title="Contact details">
      <form onSubmit={save} onChange={() => setEdited(true)} className="form-grid">
        {PROFILE_FIELDS.map(([key, label]) => (
          <label key={key}>{label}<input value={(form[key] as string) ?? ""} onChange={(e) => setForm({ ...form, [key]: e.target.value })} /></label>
        ))}
        <label className="span-2">Summary<textarea rows={3} value={form.summary ?? ""} onChange={(e) => setForm({ ...form, summary: e.target.value })} /></label>
        <ErrorBox error={action.error} />
        <div className="row gap-s"><button className="btn btn-primary" disabled={action.busy}>Save</button>{saved && <span className="muted small">Saved</span>}</div>
      </form>
    </Card>
  );
}

function AnswersSection() {
  return (
    <Card title="Answers to application questions">
      <p className="small muted">Work authorization, sponsorship, relocation, consents, self-identification and the other questions forms ask are answered once on the <Link href="/answers">Application answers</Link> page and reused on every application.</p>
      <Link className="btn btn-s" href="/answers">Open Application answers</Link>
    </Card>
  );
}

function AccountSection() {
  const action = useAction();
  const { logout } = useAuth();
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");

  const remove = async (e: React.FormEvent) => {
    e.preventDefault();
    const ok = await action.run(async () => {
      await api<void>("/account", { method: "DELETE", body: { current_password: password, confirm } });
      return true;
    });
    if (ok) await logout();
  };

  return (
    <Card title="Your data">
      <p className="small muted">Download everything stored about you (profile, facts, documents, applications, history) as JSON, or delete your account.</p>
      <div className="row gap-s">
        <button className="btn" disabled={action.busy} onClick={() => void action.run(() => download("/account/export", "job-hunter-export.json"))}>Download my data</button>
        {!open && <button className="btn btn-danger" onClick={() => setOpen(true)}>Delete account…</button>}
      </div>
      {open && (
        <form className="stack" onSubmit={remove} style={{ marginTop: ".8rem" }}>
          <Notice tone="warn">This permanently deletes your account, resumes, generated documents, applications and their history. It cannot be undone. Applications already sent to employers are not withdrawn.</Notice>
          <div className="form-grid">
            <label>Password<input type="password" required autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} /></label>
            <label>Type DELETE to confirm<input value={confirm} onChange={(e) => setConfirm(e.target.value)} /></label>
          </div>
          <ErrorBox error={action.error} />
          <div className="row gap-s">
            <button className="btn btn-danger" disabled={action.busy || confirm !== "DELETE"}>Delete my account</button>
            <button type="button" className="btn" onClick={() => { setOpen(false); setPassword(""); setConfirm(""); }}>Cancel</button>
          </div>
        </form>
      )}
    </Card>
  );
}
