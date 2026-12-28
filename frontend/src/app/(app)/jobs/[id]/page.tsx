"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { useApply, useEasy } from "@/components/applying";
import { CoverLetterCard, ResumeVersionCard } from "@/components/documents";
import { JobPanel } from "@/components/job-panel";
import { MatchExplanation } from "@/components/match";
import { Badge, Card, Empty, ErrorBox, Loading, Notice, PageHead, ScoreBadge, StatusBadge } from "@/components/ui";
import { useAction, useApi } from "@/components/useApi";
import { api } from "@/lib/api";
import { FRESHNESS, humanize, salary, timeAgo } from "@/lib/format";
import type { Analysis, Application, CoverLetter, Feed, JobDetail, Match, PipelineResult, ResumeVersion } from "@/lib/types";

export default function JobPage() {
  const { id } = useParams<{ id: string }>();
  const job = useApi<JobDetail>(`/jobs/${id}`);
  const match = useApi<Match>(`/jobs/${id}/match`, { allow404: true });
  const analysis = useApi<Analysis>(`/jobs/${id}/analysis`, { allow404: true });
  const resumes = useApi<ResumeVersion[]>(`/resume-versions?job_id=${id}`);
  const letters = useApi<CoverLetter[]>(`/cover-letters?job_id=${id}`);
  const apps = useApi<Application[]>("/applications");
  const router = useRouter();
  const feed = useApi<Feed>("/easy-apply/jobs");
  const easy = useEasy();
  const action = useAction();
  const [tone, setTone] = useState("");
  const [force, setForce] = useState(false);
  const [result, setResult] = useState<PipelineResult | { status: string; application_id: string } | null>(null);

  const existing = apps.data?.find((a) => a.job_posting_id === id);
  const j = job.data;
  // On the job list: open, not applied to and not dismissed.
  const listed = feed.data?.jobs.find((x) => x.job_id === id);
  const { apply, busy, notices } = useApply(easy, () => (j ? `${j.title} at ${j.company}` : "this job"),
    async () => { await Promise.all([feed.reload(), apps.reload()]); });
  const setState = async (state: string) => {
    await action.run(() => api(`/jobs/${id}/state`, { method: "PATCH", body: { state } }));
    if (state === "dismissed") router.push("/"); else await feed.reload();
  };
  if (job.error) return <ErrorBox error={job.error} />;
  if (!j) return <Loading />;

  const doAction = async (fn: () => Promise<unknown>, after: (() => Promise<void>)[]) => {
    const r = await action.run(fn);
    if (r !== undefined) await Promise.all(after.map((f) => f()));
    return r;
  };
  const prepare = async () => {
    const r = await doAction(() => api<PipelineResult>(`/jobs/${id}/applications`, { body: { force } }),
      [match.reload, analysis.reload, resumes.reload, letters.reload, apps.reload]);
    if (r) setResult(r as PipelineResult);
  };

  return (
    <>
      <Link href="/" className="small">← All jobs</Link>
      {notices}
      {listed ? (
        <JobPanel job={listed} sendsUnseen={easy.data?.sends_unseen ?? false} busy={busy || !easy.data}
          onApply={(first) => void apply([id], first || listed.outside.length ? [id] : [])} onLike={() => void setState(listed.liked ? "new" : "shortlisted")}
          onDismiss={() => void setState("dismissed")}
          onChanged={async () => { await Promise.all([feed.reload(), apps.reload()]); }} />
      ) : (feed.loading && !feed.data) ? <Loading /> : <>
      <PageHead title={j.title}
        sub={<>{[j.company, j.location, humanize(j.remote_type), humanize(j.employment_type)].filter(Boolean).join(" · ")}</>}
        actions={<>
          <a className="btn btn-ghost" href={j.canonical_url} target="_blank" rel="noopener noreferrer">Original posting ↗</a>
          {existing ? <Link className="btn" href={`/applications/${existing.id}`}>View application</Link> : null}
        </>} />
      <div className="row gap-s wrap">
        <ScoreBadge score={j.match_score} category={j.match_category} />
        <Badge>{FRESHNESS[j.freshness] ?? j.freshness}</Badge>
        <Badge tone={j.status === "active" ? "good" : "low"}>{humanize(j.status)}</Badge>
        {salary(j.salary_min, j.salary_max, j.salary_currency) && <Badge>{salary(j.salary_min, j.salary_max, j.salary_currency)}</Badge>}
        <span className="muted small">Source: {j.source} · discovered {timeAgo(j.discovered_at)}</span>
        {j.attribution && <span className="muted small">{j.attribution}</span>}
      </div>
      </>}
      <ErrorBox error={action.error} />

      <details className="more-tools">
      <summary>More about this job: score details, analysis, documents, interview preparation</summary>
      <div className="stack-l">
      <div><Link className="btn" href={`/jobs/${id}/prep`}>Prepare for the interview</Link></div>

      <Card title="Prepare an application" actions={existing && <StatusBadge status={existing.status} />}>
        <p className="muted small">
          The orchestrator scores this job, analyzes it, drafts a tailored resume and cover letter from your
          verified facts, then stops for your approval, unless you turned on automatic approval. You can also prepare a job your rules leave out; that one is never sent without your check.
        </p>
        <div className="row gap-s wrap">
          <button className="btn btn-primary" disabled={action.busy} onClick={() => void prepare()}>
            {action.busy ? "Agents working…" : existing ? "Regenerate materials" : "Prepare application"}
          </button>
          <label className="check"><input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} />
            Prepare even if it fails my rules or minimum score</label>
        </div>
        {result && "steps" in result && (
          <Notice tone={result.status === "awaiting_document_approval" ? "info" : "warn"}>
            {result.status === "awaiting_document_approval" ? <>Materials are ready. <Link href={`/applications/${result.application.id}`}>Review and approve them</Link>.</> :
              result.status === "busy" ? "Another agent is working on this application. Try again shortly." :
                `Stopped: ${result.halt_reason ?? result.status}`}
            <div className="small muted">Steps run: {result.steps.join(" → ") || "none"}</div>
          </Notice>
        )}
        {result && !("steps" in result) && <Notice>Queued. Agents are preparing it in the background.</Notice>}
      </Card>

      <div className="grid-2">
        <Card title="Why this score" actions={
          <button className="btn btn-s" disabled={action.busy} onClick={() => void doAction(() => api(`/jobs/${id}/match`, { body: {} }), [match.reload, job.reload])}>Re-score</button>}>
          {match.loading ? <Loading /> : match.data ? <MatchExplanation match={match.data} /> : <Empty title="Not scored yet" />}
        </Card>
        <Card title="Job analysis" actions={
          <button className="btn btn-s" disabled={action.busy} onClick={() => void doAction(() => api(`/jobs/${id}/analysis`, { body: {} }), [analysis.reload])}>
            {analysis.data ? "Re-analyze" : "Analyze"}</button>}>
          {analysis.data ? <AnalysisView a={analysis.data} /> : <Empty title="Not analyzed yet" />}
        </Card>
      </div>

      <Card title="Materials for this job" actions={<>
        <button className="btn btn-s" disabled={action.busy} onClick={() => void doAction(() => api(`/jobs/${id}/resume-versions`, { body: {} }), [resumes.reload])}>New resume version</button>
        <button className="btn btn-s" disabled={action.busy} onClick={() => void doAction(() => api(`/jobs/${id}/cover-letters`, { body: { tone: tone || null } }), [letters.reload])}>New cover letter</button>
        <select className="w-m" aria-label="Tone of the new letter" value={tone} onChange={(e) => setTone(e.target.value)}>
          <option value="">My usual tone</option><option value="informal">Informal</option>
          <option value="neutral">Neutral</option><option value="formal">Formal</option>
        </select>
      </>}>
        {!resumes.data?.length && !letters.data?.length && <Empty title="No documents yet" />}
        {resumes.data && resumes.data.length > 1 && <p className="small muted">{resumes.data.length} resume versions; showing the newest.</p>}
      </Card>
      {resumes.data?.[0] && <ResumeVersionCard version={resumes.data[0]} onChange={() => void resumes.reload()} />}
      {letters.data?.[0] && <CoverLetterCard letter={letters.data[0]} onChange={() => void letters.reload()} />}
      </div>
      </details>

      {!listed && <Card title="Description">
        {j.experience_requirements && <p><strong>Experience:</strong> {j.experience_requirements}</p>}
        <div className="tags">{j.required_skills.map((s) => <span className="tag" key={s}>{s}</span>)}</div>
        <div className="prewrap">{j.description_text}</div>
        {j.duplicates.length > 0 && <p className="small muted">Also listed on: {j.duplicates.map((d) => d.source).join(", ")}</p>}
      </Card>}
    </>
  );
}

function AnalysisView({ a }: { a: Analysis }) {
  const section = (title: string, items?: string[]) => items && items.length > 0 && (
    <div><strong className="small">{title}</strong><ul className="small">{items.map((x, i) => <li key={i}>{x}</li>)}</ul></div>
  );
  return (
    <div className="stack">
      {a.summary && <p>{a.summary}</p>}
      {a.legitimacy_flags.length > 0 && (
        <div className="alert alert-warn">Check before applying: {a.legitimacy_flags.map(humanize).join("; ")}</div>
      )}
      {section("Responsibilities", a.responsibilities)}
      {section("Required", a.requirements.required)}
      {section("Preferred", a.requirements.preferred)}
      <div className="tags">{a.matched.map((s) => <Badge key={s} tone="good">{s}</Badge>)}
        {a.missing.map((s) => <Badge key={s}>{s}</Badge>)}</div>
      <p className="small muted">Company information comes only from the posting and the employer&apos;s board.</p>
    </div>
  );
}
