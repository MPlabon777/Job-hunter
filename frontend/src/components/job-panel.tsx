"use client";

import Link from "next/link";
import { useState } from "react";
import { LikeButton } from "@/components/choices";
import { Loading, Notice, ScoreBadge } from "@/components/ui";
import { useAction, useApi } from "@/components/useApi";
import { api } from "@/lib/api";
import { postedLabel } from "@/lib/feed";
import { humanize, salary } from "@/lib/format";
import type { FeedJob, JobDetail } from "@/lib/types";

const SOURCES: Record<string, string> = {
  greenhouse: "the employer's Greenhouse board", lever: "the employer's Lever board",
  ashby: "the employer's Ashby board", smartrecruiters: "the employer's SmartRecruiters board",
  workable: "the employer's Workable board", theirstack: "TheirStack",
  adzuna: "Adzuna", browser_extension: "your browser extension", mock: "the practice job board",
};
export const sourceName = (kind: string) => SOURCES[kind] ?? humanize(kind);

export function jobFacts(j: FeedJob): string {
  const mode = humanize(j.remote_type);
  const stated = j.location?.toLowerCase().replace("on-site", "onsite").includes(mode.toLowerCase());
  return [j.location, stated ? null : mode, humanize(j.employment_type)].filter(Boolean).join(" · ");
}

/** Everything needed to decide on one job, with the way to apply always at the top. */
export function JobPanel({ job, sendsUnseen, busy, onApply, onLike, onDismiss, onChanged, hidden = false }: {
  job: FeedJob; sendsUnseen: boolean; busy: boolean;
  onApply: (reviewFirst: boolean) => void; onLike: () => void; onDismiss: () => void;
  onChanged: () => Promise<void>; hidden?: boolean;  // marked not interested: only offer to undo that
}) {
  const detail = useApi<JobDetail>(`/jobs/${job.job_id}`);
  const action = useAction();
  const [opened, setOpened] = useState(false);
  const outside = job.outside.length > 0;
  const sendsNow = sendsUnseen && !outside;
  const applied = async () => {
    if (await action.run(() => api(`/easy-apply/jobs/${job.job_id}/applied`, { method: "POST" }))) await onChanged();
  };

  return (
    <article className="panel" aria-label="Job details">
      <header className="panel-head">
        <div className="row gap-m">
          <div className="grow">
            <h2 className="panel-title">{job.title}</h2>
            <div><strong>{job.company}</strong> <span className="muted">{jobFacts(job)}</span></div>
          </div>
          <ScoreBadge score={job.score} />
        </div>
        <div className="muted small">
          {salary(job.salary_min, job.salary_max, job.salary_currency) ?? "Pay not listed"} · {postedLabel(job)} · From {sourceName(job.source)}
          {job.attribution && ` · ${job.attribution}`}
        </div>
        <div className="row gap-s wrap">
          {hidden ? <button className="btn btn-primary" onClick={onDismiss}>Show in my list again</button> : job.one_tap ? (
            <>
              <button className="btn btn-primary btn-apply" disabled={busy} onClick={() => onApply(false)}>{sendsNow ? "Apply now" : "Apply"}</button>
              {sendsNow && <button className="btn" disabled={busy} onClick={() => onApply(true)}>Fill in, let me check first</button>}
            </>
          ) : (
            <a className="btn btn-primary btn-apply" href={job.apply_url} target="_blank" rel="noopener noreferrer" onClick={() => setOpened(true)}>Apply on their site ↗</a>
          )}
          {!hidden && <LikeButton liked={job.liked} name={`${job.title} at ${job.company}`} onClick={onLike} />}
          {!hidden && <button className="btn btn-ghost" onClick={onDismiss}>Not interested</button>}
        </div>
        {!hidden && <p className="small muted">
          {!job.one_tap ? job.by_hand_reason : sendsNow
            ? "Apply now writes your resume and letter, fills in the form and sends it without another check."
            : "Your resume and cover letter are written for this job and the form is filled in. Nothing is sent until you check it."}
        </p>}
        {opened && (
          <Notice>
            <p>Did you apply on their site?</p>
            <div className="row gap-s">
              <button className="btn btn-primary btn-s" disabled={action.busy} onClick={() => void applied()}>Yes, track it</button>
              <button className="btn btn-s" onClick={() => setOpened(false)}>Not yet</button>
            </div>
            {action.error && <p className="error">{action.error}</p>}
          </Notice>
        )}
      </header>
      {outside && (
        <Notice tone="warn">
          <strong>Outside your rules, so the autopilot leaves it alone.</strong>
          <ul className="plain">{job.outside.map((r) => <li key={r}>{r}</li>)}</ul>
          <Link href="/preferences">Change my rules</Link>
        </Notice>
      )}
      {(job.matched.length > 0 || job.not_shown.length > 0) && (
        <section>
          <h3>How you match</h3>
          <div className="tags">
            {job.matched.map((s) => <span key={s} className="tag tag-have">✓ {s}</span>)}
            {job.not_shown.map((s) => <span key={s} className="tag">{s}: not in your profile</span>)}
          </div>
        </section>
      )}
      <section>
        <h3>About the job</h3>
        {detail.data ? <div className="prewrap job-text">{detail.data.description_text || "The posting has no description."}</div>
          : detail.error ? <p className="error">{detail.error}</p> : <Loading />}
      </section>
      <a className="small" href={detail.data?.canonical_url ?? job.apply_url} target="_blank" rel="noopener noreferrer">See the original posting ↗</a>
    </article>
  );
}
