"use client";

import { useState } from "react";
import { Card, ErrorBox, StatusBadge } from "@/components/ui";
import { useAction } from "@/components/useApi";
import { api, download } from "@/lib/api";
import type { CoverLetter, ResumeBullet, ResumeVersion } from "@/lib/types";

/** The same document as PDF or Word. */
export function Downloads({ path, name }: { path: string; name: string }) {
  const { busy, error, run } = useAction();
  const get = (format: "pdf" | "docx") => void run(() => download(`${path}?format=${format}`, `${name}.${format}`));
  return (
    <>
      <button className="btn btn-s btn-ghost" disabled={busy} onClick={() => get("pdf")}>{busy ? "Preparing…" : "Download PDF"}</button>
      <button className="btn btn-s btn-ghost" disabled={busy} onClick={() => get("docx")}>Word</button>
      <ErrorBox error={error} />
    </>
  );
}

function Bullets({ items }: { items: ResumeBullet[] }) {
  return (
    <ul>
      {items.map((b, i) => (
        <li key={i} title={b.original_text ? `Original: ${b.original_text}` : "Verified wording"}>
          {b.text}{b.original_text && <span className="tag tag-ai">reworded</span>}
        </li>
      ))}
    </ul>
  );
}

export function ResumePreview({ version }: { version: ResumeVersion }) {
  const c = version.content;
  const contact = [c.header.location, c.header.email, c.header.phone, c.header.linkedin].filter(Boolean);
  return (
    <div className="paper">
      <h3 className="paper-name">{c.header.name}</h3>
      {c.header.headline && <div className="paper-sub">{c.header.headline}</div>}
      <div className="paper-contact">{contact.join(" · ")}</div>
      {c.summary.text && (<><h4>Summary</h4><p>{c.summary.text}</p></>)}
      {c.skills.length > 0 && (<><h4>Skills</h4>
        {c.skills.map((g) => <p key={g.category}><strong>{g.category}:</strong> {g.items.join(", ")}</p>)}</>)}
      {c.experience.length > 0 && (<><h4>Experience</h4>
        {c.experience.map((j) => (
          <div key={j.fact_id} className="paper-job">
            <div className="row between"><strong>{j.title} · {j.company}</strong>
              <span className="muted small">{j.start ?? ""} – {j.end ?? "Present"}</span></div>
            <Bullets items={j.bullets} />
          </div>
        ))}</>)}
      {c.projects.length > 0 && (<><h4>Projects</h4>
        {c.projects.map((p) => (
          <div key={p.fact_id}><strong>{p.name}</strong>
            {p.technologies.length > 0 && <span className="muted small"> ({p.technologies.join(", ")})</span>}
            <Bullets items={p.bullets} /></div>
        ))}</>)}
      {c.education.length > 0 && (<><h4>Education</h4>
        {c.education.map((e) => <p key={e.fact_id}>{[e.degree, e.institution, e.details].filter(Boolean).join(", ")}</p>)}</>)}
      {c.certifications.length > 0 && (<><h4>Certifications</h4>
        <ul>{c.certifications.map((x) => <li key={x.fact_id}>{x.text}</li>)}</ul></>)}
      {c.languages.length > 0 && (<><h4>Languages</h4>
        <p>{c.languages.map((x) => x.text).join(", ")}</p></>)}
    </div>
  );
}

function Decision({ path, status, onDone }: { path: string; status: string; onDone: () => void }) {
  const { busy, error, run } = useAction();
  if (status !== "draft") return null;
  const decide = async (approved: boolean) => {
    const r = await run(() => api(path, { body: { approved } }));
    if (r !== undefined) onDone();
  };
  return (
    <>
      <button className="btn btn-s btn-primary" disabled={busy} onClick={() => void decide(true)}>Approve</button>
      <button className="btn btn-s" disabled={busy} onClick={() => void decide(false)}>Reject</button>
      <ErrorBox error={error} />
    </>
  );
}

export function ResumeVersionCard({ version, onChange, decide = true }: {
  version: ResumeVersion; onChange: () => void; decide?: boolean;
}) {
  return (
    <Card title={<>Tailored resume <StatusBadge status={version.status} /></>} actions={<>
      {decide && <Decision path={`/resume-versions/${version.id}/decision`} status={version.status} onDone={onChange} />}
      <Downloads path={`/resume-versions/${version.id}/download`} name="resume" />
    </>}>
      <p className="small muted">
        Built from {version.fact_ids.length} verified facts{version.model ? `, wording checked after ${version.model} edits` : ", verified wording only"}.
        Hover a line to see its source.
      </p>
      <ResumePreview version={version} />
    </Card>
  );
}

export function CoverLetterCard({ letter, onChange, decide = true, editable = true }: {
  letter: CoverLetter; onChange: (newId?: string) => void; decide?: boolean; editable?: boolean;
}) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(letter.content);
  const { busy, error, run } = useAction();
  const save = async () => {
    const r = await run(() => api<CoverLetter>(`/cover-letters/${letter.id}/edits`, { body: { content: text } }));
    if (r) { setEditing(false); onChange(r.id); }
  };
  return (
    <Card title={<>Cover letter <StatusBadge status={letter.status} /></>} actions={<>
      {decide && !editing && <Decision path={`/cover-letters/${letter.id}/decision`} status={letter.status} onDone={() => onChange()} />}
      {editable && !editing && <button className="btn btn-s btn-ghost" onClick={() => setEditing(true)}>Edit</button>}
      <Downloads path={`/cover-letters/${letter.id}/download`} name="cover-letter" />
    </>}>
      <p className="small muted">
        {letter.model === "user-edit" ? "Your edited version." : letter.model ? `Written with ${letter.model} and checked against your verified facts.` : "Rule-based letter from your verified facts."}
      </p>
      {editing ? (
        <div className="stack">
          <textarea rows={14} value={text} onChange={(e) => setText(e.target.value)} />
          <p className="small muted">Your edit is saved as a new version; the original is kept.</p>
          <div className="row gap-s">
            <button className="btn btn-primary btn-s" disabled={busy} onClick={() => void save()}>Save as new version</button>
            <button className="btn btn-s" onClick={() => { setEditing(false); setText(letter.content); }}>Cancel</button>
          </div>
          <ErrorBox error={error} />
        </div>
      ) : <div className="paper letter">{letter.content}</div>}
    </Card>
  );
}
