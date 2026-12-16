"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Badge, Card, ErrorBox, Notice } from "@/components/ui";
import { useAction, useApi } from "@/components/useApi";
import { api } from "@/lib/api";
import { humanize } from "@/lib/format";
import type { ApplicationAnswer, ApplicationDetail, PipelineResult } from "@/lib/types";

const SOURCE: Record<string, string> = {
  profile: "Your profile", document: "Approved document", saved_answer: "Your saved answer",
  approved_cover_letter: "Approved cover letter",
};

function PreviewImage({ appId, version }: { appId: string; version: string }) {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    let revoke: string | null = null;
    api<Blob>(`/applications/${appId}/preview.png`, { raw: true })
      .then((b) => { revoke = URL.createObjectURL(b); setUrl(revoke); })
      .catch(() => setUrl(null));
    return () => { if (revoke) URL.revokeObjectURL(revoke); };
  }, [appId, version]);
  return url ? <details><summary className="small">Screenshot of the filled form</summary>
    <img src={url} alt="Filled application form" className="shot" /></details> : null;
}

export function SubmissionPanel({ app, onChange }: { app: ApplicationDetail; onChange: () => Promise<void> }) {
  const answers = useApi<ApplicationAnswer[]>(`/applications/${app.id}/answers?v=${encodeURIComponent(app.updated_at)}`);
  const action = useAction();
  const [message, setMessage] = useState<string | null>(null);
  const latest = (kind: string) => app.approvals.find((x) => x.kind === kind);
  const submission = latest("submission");
  const questions = latest("questions");
  const manual = latest("manual_action");
  const awaitingSubmit = app.status === "pending_approval" && submission?.status === "pending";

  const after = async (r: PipelineResult | undefined) => {
    if (!r) return;
    setMessage(r.application.status === "applied" ? "Submitted. The confirmation is recorded below."
      : r.status === "awaiting_submission_approval" ? "The form is filled. Check the answers and approve the submission."
      : r.halt_reason ?? humanize(r.status));
    await Promise.all([onChange(), answers.reload()]);
  };
  const prepare = () => action.run(() => api<PipelineResult>(`/applications/${app.id}/submission`, { method: "POST" })).then(after);
  const decide = (approved: boolean) => action.run(() => api<PipelineResult>(`/applications/${app.id}/submission/decision`, { body: { approved } })).then(after);
  const simple = async (path: string, done: string) => {
    const r = await action.run(() => api(`/applications/${app.id}/${path}`, { method: "POST" }));
    if (r) { setMessage(done); await onChange(); }
  };

  const lastFailure = [...app.events].reverse().find((e) => e.to_status === "failed");
  const failure = lastFailure ? String(lastFailure.evidence?.error ?? lastFailure.evidence?.reason ?? "") || null : null;
  const retry = () => action.run(() => api<PipelineResult>(`/jobs/${app.job_posting_id}/applications`, { body: { force: true } })).then(after);

  const showAnswers = (awaitingSubmit || app.status === "applied" || questions?.status === "pending") && !!answers.data?.length;
  if (!["ready_to_submit", "pending_approval", "submission_uncertain", "applied", "failed"].includes(app.status) || (app.status === "pending_approval" && !awaitingSubmit)) return null;

  return (
    <Card title="Submission" className={awaitingSubmit || app.status === "submission_uncertain" ? "card-highlight" : ""}>
      <ErrorBox error={action.error} />
      {message && <Notice>{message}</Notice>}
      {app.status === "ready_to_submit" && (
        <>
          {manual?.status === "pending" && <Notice tone="warn">{String(manual.payload_snapshot.detail ?? "This site needs you to act.")}{" "}
            {typeof manual.payload_snapshot.url === "string"
              ? <a href={manual.payload_snapshot.url} target="_blank" rel="noopener noreferrer">Open the application form</a>
              : "Open the application on the employer's site"}, apply yourself (the browser extension can fill it), then record it under “Track the outcome”.</Notice>}
          {questions?.status === "pending" && (
            <Notice tone="warn">
              These required questions have no confirmed answer, so nothing was guessed:
              <ul>{(questions.payload_snapshot.questions as { label: string; reason: string }[]).map((q) => <li key={q.label}><strong>{q.label}</strong> <span className="muted">({q.reason})</span></li>)}</ul>
              Save your answers under <Link href="/profile">Profile → Answers to common application questions</Link>, then prepare again.
            </Notice>
          )}
          <p className="small muted">Opens the employer&apos;s official form, fills it from your verified profile, saved answers and approved documents, and shows you every answer. In assisted mode nothing is submitted until you approve.</p>
          <div><button className="btn btn-primary" disabled={action.busy} onClick={() => void prepare()}>{action.busy ? "Filling the form…" : "Prepare submission"}</button></div>
        </>
      )}
      {awaitingSubmit && <p>Check every answer below. Approving submits exactly this form; if anything changes before then, you will be asked again.</p>}
      {showAnswers && (
        <table className="table">
          <thead><tr><th>Question</th><th>Answer</th><th>From</th></tr></thead>
          <tbody>
            {answers.data!.map((x) => (
              <tr key={x.id}>
                <td>{x.field_label}</td>
                <td>{x.field_type === "file" ? <Badge tone="info">{x.answer?.split(":")[0].replace("_", " ")}</Badge> : <span className="prewrap">{(x.answer ?? "").slice(0, 300)}</span>}
                  {x.sensitive && <Badge tone="ok">sensitive</Badge>}</td>
                <td className="muted small">{SOURCE[x.source] ?? x.source}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {submission && Array.isArray(submission.payload_snapshot.skipped_optional) && (submission.payload_snapshot.skipped_optional as string[]).length > 0 && awaitingSubmit && (
        <p className="small muted">Left blank (optional, no confirmed answer): {(submission.payload_snapshot.skipped_optional as string[]).join("; ")}</p>
      )}
      {(awaitingSubmit || app.status === "applied") && <PreviewImage appId={app.id} version={submission?.id ?? ""} />}
      {awaitingSubmit && (
        <div className="row gap-s">
          <button className="btn btn-primary" disabled={action.busy} onClick={() => void decide(true)}>{action.busy ? "Submitting…" : "Approve and submit"}</button>
          <button className="btn" disabled={action.busy} onClick={() => void decide(false)}>Don&apos;t submit</button>
        </div>
      )}
      {app.status === "submission_uncertain" && (
        <>
          <Notice tone="warn">The last submission attempt did not show a confirmation. It will not be sent again until you know what happened.</Notice>
          <div className="row gap-s wrap">
            <button className="btn btn-primary" disabled={action.busy} onClick={() => void simple("verify-submission", "Checked with the employer's system.")}>Check status</button>
            <button className="btn" disabled={action.busy} onClick={() => void simple("not-submitted", "Marked as not submitted. You can prepare it again.")}>It did not go through</button>
          </div>
          <p className="small muted">If you received a confirmation email, record it as “Applied” under Track the outcome.</p>
        </>
      )}
      {app.status === "failed" && (
        <>
          <Notice tone="warn">{failure ?? "The last attempt failed."} Nothing will be sent again unless you prepare it again.</Notice>
          <div><button className="btn" disabled={action.busy} onClick={() => void retry()}>{action.busy ? "Preparing…" : "Prepare again"}</button></div>
        </>
      )}
      {app.status === "applied" && Boolean(app.confirmation.reference) && <p>Confirmation: <strong>{String(app.confirmation.reference)}</strong></p>}
    </Card>
  );
}
