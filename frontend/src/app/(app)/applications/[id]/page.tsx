"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { CoverLetterCard, ResumeVersionCard } from "@/components/documents";
import { Card, ErrorBox, Loading, Notice, PageHead, StatusBadge } from "@/components/ui";
import { useAction, useApi } from "@/components/useApi";
import { api } from "@/lib/api";
import { dateTime, humanize } from "@/lib/format";
import type { ApplicationDetail, CoverLetter, PipelineResult, ResumeVersion } from "@/lib/types";
import { SubmissionPanel } from "./submission";

const MANUAL = ["applied", "under_review", "interview", "offer", "rejected", "withdrawn", "closed"];

export default function ApplicationPage() {
  const { id } = useParams<{ id: string }>();
  const app = useApi<ApplicationDetail>(`/applications/${id}`);
  const a = app.data;
  const resume = useApi<ResumeVersion>(a?.resume_version_id ? `/resume-versions/${a.resume_version_id}` : null);
  const letter = useApi<CoverLetter>(a?.cover_letter_id ? `/cover-letters/${a.cover_letter_id}` : null);
  const action = useAction();
  const [reason, setReason] = useState("");
  const [nextStatus, setNextStatus] = useState("");
  const [note, setNote] = useState("");
  const [outcome, setOutcome] = useState<string | null>(null);

  if (app.error) return <ErrorBox error={app.error} />;
  if (!a) return <Loading />;
  const pending = a.status === "pending_approval" && a.approvals.some((x) => x.kind === "documents" && x.status === "pending");
  const reloadAll = async () => { await Promise.all([app.reload(), resume.reload(), letter.reload()]); };

  const decide = async (approved: boolean) => {
    const r = await action.run(() => api<PipelineResult>(`/applications/${id}/documents/decision`,
      { body: { approved, reason: reason || null } }));
    if (r) {
      setOutcome(r.status === "awaiting_submission_approval" ? "Approved. The form has been filled; check it below before it is submitted."
        : r.application.status === "applied" ? "Approved and submitted."
        : r.application.status === "ready_to_submit" ? `Approved. ${r.halt_reason ?? "Ready to submit."}`
        : approved ? "Approved. Research-only mode keeps it prepared without submitting." : "Rejected. Regenerate the materials from the job page when you are ready.");
      await Promise.all([app.reload(), resume.reload(), letter.reload()]);
    }
  };
  const setStatus = async () => {
    if (!nextStatus) return;
    const r = await action.run(() => api(`/applications/${id}/status`, { method: "PATCH", body: { status: nextStatus, note: note || null } }));
    if (r) { setNextStatus(""); setNote(""); await app.reload(); }
  };

  return (
    <>
      <PageHead title={a.job_title ?? "Application"} sub={<>{a.company} · <StatusBadge status={a.status} /></>}
        actions={<>
          {["applied", "under_review", "interview", "offer"].includes(a.status) && <Link className="btn" href={`/interviews?application=${id}`}>Add interview</Link>}
          <Link className="btn btn-ghost" href={`/jobs/${a.job_posting_id}`}>View job</Link></>} />
      <ErrorBox error={action.error} />
      {outcome && <Notice>{outcome}</Notice>}
      {pending && (
        <Card title="Your approval is needed" className="card-highlight">
          <p>Review the tailored resume and cover letter below. Approving records your decision for this exact pair of documents.</p>
          <input placeholder="Optional note (for example, what to change)" value={reason} onChange={(e) => setReason(e.target.value)} />
          <div className="row gap-s">
            <button className="btn btn-primary" disabled={action.busy} onClick={() => void decide(true)}>Approve documents</button>
            <button className="btn" disabled={action.busy} onClick={() => void decide(false)}>Reject</button>
          </div>
        </Card>
      )}
      <SubmissionPanel app={a} onChange={reloadAll} />
      <div className="grid-2">
        <Card title="Timeline">
          <ol className="timeline">
            {a.events.map((e, i) => (
              <li key={i}>
                <div><StatusBadge status={e.to_status} /> <span className="muted small">by {e.actor}</span></div>
                <div className="muted small">{dateTime(e.created_at)}</div>
                {Object.keys(e.evidence).length > 0 && (
                  <div className="small muted">{Object.entries(e.evidence).filter(([k, v]) => v !== null && typeof v !== "object" && !k.endsWith("_id") && !k.endsWith("_hash") && !k.endsWith("_key"))
                    .map(([k, v]) => `${humanize(k)}: ${String(v)}`).join(" · ")}</div>
                )}
              </li>
            ))}
          </ol>
        </Card>
        <Card title="Track the outcome">
          <p className="small muted">Record what happened outside the app, such as an interview invitation, or that you applied yourself.</p>
          <select value={nextStatus} onChange={(e) => setNextStatus(e.target.value)} aria-label="New status">
            <option value="">Choose a status…</option>
            {MANUAL.map((s) => <option key={s} value={s}>{humanize(s)}</option>)}
          </select>
          <input placeholder="Note (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
          <button className="btn" disabled={!nextStatus || action.busy} onClick={() => void setStatus()}>Save status</button>
          {a.submitted_at && <p className="small">Submitted {dateTime(a.submitted_at)}</p>}
          {Object.keys(a.confirmation).length > 0 && <pre className="small">{JSON.stringify(a.confirmation, null, 2)}</pre>}
          <h3 className="small">Approvals</h3>
          <ul className="small">
            {a.approvals.map((x) => <li key={x.id}>{humanize(x.kind)}: <StatusBadge status={x.status} /> <span className="muted">{dateTime(x.decided_at ?? x.created_at)}</span></li>)}
          </ul>
        </Card>
      </div>
      {resume.data && <ResumeVersionCard version={resume.data} decide={false} onChange={() => void resume.reload()} />}
      {letter.data && <CoverLetterCard letter={letter.data} decide={false} editable={false} onChange={() => void letter.reload()} />}
    </>
  );
}
