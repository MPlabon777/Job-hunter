"use client";

import Link from "next/link";
import { useState } from "react";
import { Card, ErrorBox, Loading, Notice, PageHead } from "@/components/ui";
import { useAction, useApi } from "@/components/useApi";
import { api, download } from "@/lib/api";
import { factText, toList } from "@/lib/format";
import type { Fact, Profile, Resume } from "@/lib/types";

const CONTACT: [keyof Profile, string, string][] = [
  ["first_name", "First name", "text"], ["last_name", "Last name", "text"],
  ["headline", "What you do, in a few words", "text"], ["contact_email", "Email", "email"],
  ["phone", "Phone", "tel"], ["location", "City and state", "text"], ["linkedin_url", "LinkedIn link", "url"],
];
const EMPTY_JOB = { title: "", company: "", start: "", end: "", current: false, lines: "" };

export default function BuildPage() {
  const profile = useApi<Profile>("/profile");
  const facts = useApi<Fact[]>("/profile/facts?status=verified");
  const [resume, setResume] = useState<Resume | null>(null);
  const action = useAction();
  if (!profile.data || !facts.data) return profile.error || facts.error ? <ErrorBox error={profile.error ?? facts.error} /> : <Loading />;
  const of = (kind: string) => facts.data!.filter((f) => f.kind === kind);
  const added = (kind: string) => of(kind).length > 0 && (
    <ul className="small">{of(kind).map((f) => <li key={f.id}>{factText(f.kind, f.payload)}</li>)}</ul>
  );
  const ready = Boolean(profile.data.first_name || profile.data.last_name) && of("job").length > 0;
  const create = async () => {
    const r = await action.run(() => api<Resume>("/resumes/from-profile", { method: "POST" }));
    if (r) setResume(r);
  };
  return (
    <div className="easy">
      <PageHead title="Build your resume" sub="Fill in what is true for you. The app writes and arranges it for every job you apply to, and never adds anything you did not say." />
      <Contact profile={profile.data} onSaved={profile.setData} />
      <Card title="Jobs">{added("job")}<JobForm onSaved={facts.reload} /></Card>
      <Card title="Skills">{added("skill")}
        <OneLine label="Skills you have used, separated by commas" button="Add skills" save={(text) => api("/profile/facts", { body: { kind: "skill", payload: { category: "Skills", items: toList(text) } } })} onSaved={facts.reload} /></Card>
      <Card title="Education">{added("education")}<EducationForm onSaved={facts.reload} /></Card>
      <Card title="Certificates">{added("certification")}
        <OneLine label="Certificate and who gave it" button="Add certificate" save={(text) => api("/profile/facts", { body: { kind: "certification", payload: { name: text, issuer: null } } })} onSaved={facts.reload} /></Card>
      <Card title="Make the resume" className="card-highlight">
        <ErrorBox error={action.error} />
        {resume ? (
          <Notice>Your resume is ready and Easy apply will tailor it to each job. <Link href="/apply">Find jobs to apply to</Link>
            <div><button className="btn btn-s" onClick={() => void action.run(() => download(`/resumes/${resume.id}/download`, "resume.docx"))}>Download it</button></div></Notice>
        ) : <>
          <p className="small muted">{ready ? "You can come back and add more at any time." : "Add your name and at least one job first."}</p>
          <div><button className="btn btn-primary" disabled={!ready || action.busy} onClick={() => void create()}>{action.busy ? "Making it…" : "Make my resume"}</button></div>
        </>}
      </Card>
    </div>
  );
}

function Contact({ profile, onSaved }: { profile: Profile; onSaved: (p: Profile) => void }) {
  const action = useAction();
  const [form, setForm] = useState<Partial<Profile>>(profile);
  const [saved, setSaved] = useState(false);
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    const body = Object.fromEntries([...CONTACT.map(([k]) => k), "summary" as const].map((k) => [k, form[k] || null]));
    const r = await action.run(() => api<Profile>("/profile", { method: "PATCH", body }));
    if (r) { onSaved(r); setSaved(true); }
  };
  return (
    <Card title="About you">
      <form className="form-grid" onSubmit={save} onChange={() => setSaved(false)}>
        {CONTACT.map(([k, label, type]) => <label key={k}>{label}<input type={type} value={(form[k] as string) ?? ""} onChange={(e) => setForm({ ...form, [k]: e.target.value })} /></label>)}
        <label className="span-2">Two or three lines about you<textarea rows={3} value={form.summary ?? ""} onChange={(e) => setForm({ ...form, summary: e.target.value })} /></label>
        <div className="row gap-s span-2"><button className="btn btn-primary btn-s" disabled={action.busy}>Save details</button>{saved && <span className="small muted">Saved</span>}</div>
      </form>
      <ErrorBox error={action.error} />
    </Card>
  );
}

function JobForm({ onSaved }: { onSaved: () => Promise<void> }) {
  const action = useAction();
  const [job, setJob] = useState(EMPTY_JOB);
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    const bullets = job.lines.split("\n").map((l) => l.replace(/^[\s•*-]+/, "").trim()).filter(Boolean);
    const r = await action.run(() => api("/profile/jobs", { body: { title: job.title, company: job.company, start: job.start, end: job.current ? null : job.end, bullets } }));
    if (r) { setJob(EMPTY_JOB); await onSaved(); }
  };
  const month = { type: "month", pattern: "(19|20)[0-9]{2}-(0[1-9]|1[0-2])", placeholder: "2023-05", title: "Year and month, such as 2023-05" };
  return (
    <form className="form-grid" onSubmit={save}>
      <label>Job title<input required maxLength={200} value={job.title} onChange={(e) => setJob({ ...job, title: e.target.value })} /></label>
      <label>Company<input required maxLength={200} value={job.company} onChange={(e) => setJob({ ...job, company: e.target.value })} /></label>
      <label>Started<input {...month} required value={job.start} onChange={(e) => setJob({ ...job, start: e.target.value })} /></label>
      <label>Ended<input {...month} required={!job.current} disabled={job.current} value={job.current ? "" : job.end} onChange={(e) => setJob({ ...job, end: e.target.value })} /></label>
      <label className="check span-2"><input type="checkbox" checked={job.current} onChange={(e) => setJob({ ...job, current: e.target.checked })} /> I work here now</label>
      <label className="span-2">What you did, one thing per line<textarea rows={5} value={job.lines} placeholder={"Built the test suite for the payments app\nCut release checks from 3 days to 1"} onChange={(e) => setJob({ ...job, lines: e.target.value })} /></label>
      <div className="span-2"><button className="btn btn-s" disabled={action.busy}>Add this job</button></div>
      <ErrorBox error={action.error} />
    </form>
  );
}

function EducationForm({ onSaved }: { onSaved: () => Promise<void> }) {
  const action = useAction();
  const [f, setF] = useState({ degree: "", institution: "", details: "" });
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    const r = await action.run(() => api("/profile/facts", { body: { kind: "education", payload: { degree: f.degree.trim(), institution: f.institution.trim() || null, details: f.details.trim() || null } } }));
    if (r) { setF({ degree: "", institution: "", details: "" }); await onSaved(); }
  };
  return (
    <form className="form-grid" onSubmit={save}>
      <label>Degree or course<input required value={f.degree} onChange={(e) => setF({ ...f, degree: e.target.value })} /></label>
      <label>School<input value={f.institution} onChange={(e) => setF({ ...f, institution: e.target.value })} /></label>
      <label>Year or details<input value={f.details} onChange={(e) => setF({ ...f, details: e.target.value })} /></label>
      <div className="span-2"><button className="btn btn-s" disabled={action.busy}>Add education</button></div>
      <ErrorBox error={action.error} />
    </form>
  );
}

function OneLine({ label, button, save, onSaved }: { label: string; button: string; save: (text: string) => Promise<unknown>; onSaved: () => Promise<void> }) {
  const action = useAction();
  const [text, setText] = useState("");
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (await action.run(() => save(text.trim()))) { setText(""); await onSaved(); }
  };
  return (
    <form className="stack" onSubmit={submit}>
      <label>{label}<input required pattern=".*[^\s,].*" value={text} onChange={(e) => setText(e.target.value)} /></label>
      <div><button className="btn btn-s" disabled={action.busy}>{button}</button></div>
      <ErrorBox error={action.error} />
    </form>
  );
}
