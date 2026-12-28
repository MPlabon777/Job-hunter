"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { Downloads, ResumePreview } from "@/components/documents";
import { AnswerTable, PreviewImage } from "@/components/filled-form";
import { ErrorBox, Loading, Notice, PageHead } from "@/components/ui";
import { useAction, useApi } from "@/components/useApi";
import { api } from "@/lib/api";
import type { ApplicationAnswer, ApplicationDetail, CoverLetter, EasyApply, ResumeVersion } from "@/lib/types";

const TABS = ["Answers", "Resume", "Cover letter"] as const;

/** The one check before an application goes out: the answers, resume and letter together. */
export default function ReviewPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const app = useApi<ApplicationDetail>(`/applications/${id}`);
  const a = app.data;
  const answers = useApi<ApplicationAnswer[]>(`/applications/${id}/answers`);
  const resume = useApi<ResumeVersion>(a?.resume_version_id ? `/resume-versions/${a.resume_version_id}` : null);
  const letter = useApi<CoverLetter>(a?.cover_letter_id ? `/cover-letters/${a.cover_letter_id}` : null);
  const action = useAction();
  const [tab, setTab] = useState<(typeof TABS)[number]>("Answers");

  if (app.error) return <ErrorBox error={app.error} />;
  if (!a) return <Loading />;
  const preview = a.approvals.find((x) => x.kind === "submission" && x.status === "pending");
  if (a.status !== "pending_approval" || !preview) {
    return (
      <>
        <PageHead title={a.job_title ?? "Application"} sub={a.company} />
        <Notice>This application is not waiting to be sent. <Link href={`/applications/${id}`}>See where it stands</Link> or <Link href="/applications">go back to Applications</Link>.</Notice>
      </>
    );
  }
  const blank = Array.isArray(preview.payload_snapshot.skipped_optional) ? preview.payload_snapshot.skipped_optional as string[] : [];

  // After each one, go straight to the next that is ready.
  const next = async () => {
    const d = await api<EasyApply>("/easy-apply").catch(() => null);
    const following = d?.items.find((i) => i.stage === "review" && i.application_id !== id);
    router.push(following ? `/apply/${following.application_id}` : "/applications");
  };
  const finish = async (fn: () => Promise<unknown>) => {
    if (await action.run(fn) !== undefined) await next();
    else await app.reload();
  };
  const send = () => finish(() => api(`/easy-apply/${id}/send`, { body: { preview_hash: preview.snapshot_hash } }));
  const unpause = async () => {
    if (await action.run(() => api("/automation/resume", { method: "POST" })) !== undefined) window.dispatchEvent(new Event("automation-changed"));
  };
  const skip = () => finish(() => api(`/easy-apply/${id}/skip`, { method: "POST" }));

  return (
    <div className="easy">
      <PageHead title={a.job_title ?? "Application"} sub={<>{a.company} · <Link href={`/jobs/${a.job_posting_id}`}>View job</Link></>} />
      <Notice>The form is filled in on {hostOf(preview.payload_snapshot.url)}. Nothing has been submitted yet.</Notice>
      <div className="tabs" role="tablist">
        {TABS.map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "tab tab-on" : "tab"} onClick={() => setTab(t)}>{t}</button>
        ))}
      </div>
      <div role="tabpanel" className="stack">
        {tab === "Answers" && (answers.data ? <div className="card">
          <AnswerTable answers={answers.data} />
          {blank.length > 0 && <p className="small muted">Left blank (optional, no confirmed answer): {blank.join("; ")}</p>}
          <PreviewImage appId={id} version={preview.id} />
          <p className="small muted">Something wrong? Change it under <Link href="/answers">Application answers</Link> or <Link href="/profile">Profile</Link>, then <Link href={`/applications/${id}`}>fill the form again</Link>.</p>
        </div> : <Loading />)}
        {tab === "Resume" && (resume.data ? <>
          <ResumePreview version={resume.data} />
          <div className="row gap-s"><Downloads path={`/resume-versions/${resume.data.id}/download`} name="resume" /></div>
        </> : <Loading />)}
        {tab === "Cover letter" && (letter.data ? <>
          <div className="paper letter">{letter.data.content}</div>
          <div className="row gap-s"><Downloads path={`/cover-letters/${letter.data.id}/download`} name="cover-letter" /></div>
        </> : <Loading />)}
        <ErrorBox error={answers.error ?? resume.error ?? letter.error} />
      </div>
      <div className="easy-bar">
        {/* Next to the button, where it is seen; the top of the page may be far away. */}
        {action.error && <div className="easy-bar-error"><ErrorBox error={action.error} />
          {action.error.includes("paused") && <button className="btn btn-s" onClick={() => void unpause()}>Resume automation</button>}</div>}
        <button className="btn btn-ghost" disabled={action.busy} onClick={() => void skip()}>Skip job</button>
        <button className="btn btn-primary btn-big" disabled={action.busy || !answers.data || !resume.data} onClick={() => void send()}>
          {action.busy ? "Working…" : "Send application"}</button>
      </div>
    </div>
  );
}

function hostOf(url: unknown): string {
  try { return new URL(String(url)).hostname; } catch { return "the employer's site"; }
}
