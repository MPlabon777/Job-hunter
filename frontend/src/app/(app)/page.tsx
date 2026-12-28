"use client";

import Link from "next/link";
import { useState } from "react";
import { Card, Empty, ErrorBox, Loading, PageHead, ScoreBadge, Stat, StatusBadge } from "@/components/ui";
import { useAction, useApi } from "@/components/useApi";
import { api } from "@/lib/api";
import { FRESHNESS, humanize, timeAgo, whenShort } from "@/lib/format";
import type { AgentRun, AnswerProfile, Application, Fact, InboxQuestion, Interview, Job, Summary } from "@/lib/types";

export default function Overview() {
  const summary = useApi<Summary>("/reports/summary?days=7");
  const top = useApi<Job[]>("/jobs?sort=score&limit=6");
  const pending = useApi<Application[]>("/applications?needs_you=true");
  const runs = useApi<AgentRun[]>("/agent-runs?limit=8");
  const facts = useApi<Fact[]>("/profile/facts");
  const answers = useApi<AnswerProfile>("/profile/answer-profile");
  const questions = useApi<InboxQuestion[]>("/profile/questions");
  const [now] = useState(() => new Date().toISOString());
  const interviews = useApi<Interview[]>(`/interviews?start=${encodeURIComponent(now)}`);
  const search = useAction();

  const runSearch = async () => {
    await search.run(() => api("/searches", { method: "POST" }));
    await Promise.all([summary.reload(), top.reload(), runs.reload()]);
  };
  const s = summary.data;
  const verified = facts.data?.filter((f) => f.status === "verified").length ?? 0;
  const unreviewed = facts.data?.filter((f) => f.status === "extracted").length ?? 0;

  return (
    <>
      <PageHead title="Overview" sub="What your agents found and what needs you."
        actions={<>
          <Link className="btn btn-primary" href="/apply">Easy apply</Link>
          <button className="btn" disabled={search.busy} onClick={() => void runSearch()}>
            {search.busy ? "Searching…" : "Search for jobs now"}</button></>} />
      <ErrorBox error={search.error ?? summary.error} />
      {facts.data && verified === 0 && (
        <div className="alert alert-warn">
          {facts.data.length === 0 ? "Upload your resume to get started. " :
            `${unreviewed} resume facts are waiting for review. `}
          Agents only use facts you have verified. <Link href="/profile">Go to profile</Link>
        </div>
      )}
      {questions.data && questions.data.length > 0 && (
        <div className="alert alert-warn">
          {questions.data.length} new application question{questions.data.length === 1 ? " is" : "s are"} waiting for your answer.
          Answer once and every application that asks it continues. <Link href="/answers">Answer now</Link>
        </div>
      )}
      {answers.data && answers.data.answered < 10 && (
        <div className="alert alert-info">
          Fill in your answer profile ({answers.data.answered} of {answers.data.total} saved) so applications don&apos;t stop to ask about work authorization, relocation, consents and the like. <Link href="/answers">Fill it in</Link>
        </div>
      )}
      {interviews.data && interviews.data.length > 0 && (
        <Card title="Next interviews" actions={<Link href="/interviews" className="small">Calendar</Link>}>
          <ul className="list">
            {interviews.data.slice(0, 3).map((i) => (
              <li key={i.id}><strong>{whenShort(i.starts_at)}</strong>
                <span>{i.job_title}<span className="muted"> · {i.company}</span></span>
                <Link className="right small" href={`/jobs/${i.job_id}/prep`}>Prepare</Link></li>
            ))}
          </ul>
        </Card>
      )}
      <div className="stats">
        <Stat label="New jobs (7 days)" value={s?.jobs_discovered ?? "–"} href="/jobs" />
        <Stat label="Highly relevant" value={s?.matches_by_category.highly_relevant ?? 0} href="/jobs?sort=score" />
        <Stat label="Waiting for you" value={s?.pending_approvals ?? "–"} href="/applications?status=needs_you" />
        <Stat label="Applied (7 days)" value={s?.applications_submitted ?? "–"} href="/applications" />
      </div>
      <div className="grid-2">
        <Card title="Needs you">
          {pending.loading ? <Loading /> : !pending.data?.length ? <Empty title="Nothing waiting for you" /> : (
            <ul className="list">
              {pending.data.map((a) => (
                <li key={a.id}><Link href={`/applications/${a.id}`}>{a.job_title}</Link>
                  <span className="muted"> · {a.company}</span>
                  <span className="right"><StatusBadge status={a.status} /></span></li>
              ))}
            </ul>
          )}
        </Card>
        <Card title="Best matches" actions={<Link href="/jobs?sort=score" className="small">All jobs</Link>}>
          {top.loading ? <Loading /> : !top.data?.length ? (
            <Empty title="No jobs yet">Set your target titles in <Link href="/preferences">preferences</Link>, then run a search.</Empty>
          ) : (
            <ul className="list">
              {top.data.map((j) => (
                <li key={j.id}><ScoreBadge score={j.match_score} category={j.match_category} />
                  <Link href={`/jobs/${j.id}`}>{j.title}</Link>
                  <span className="muted"> · {j.company} · {FRESHNESS[j.freshness] ?? j.freshness}</span></li>
              ))}
            </ul>
          )}
        </Card>
      </div>
      <Card title="Recent agent activity" actions={<Link href="/activity" className="small">All activity</Link>}>
        {!runs.data?.length ? <Empty title="No agent runs yet" /> : (
          <table className="table">
            <tbody>
              {runs.data.map((r) => (
                <tr key={r.id}>
                  <td><Link href={`/activity?run=${r.id}`}>{humanize(r.agent)} agent</Link></td>
                  <td><StatusBadge status={r.status} /></td>
                  <td className="muted">{timeAgo(r.started_at)}</td>
                  <td className="muted small">{r.error ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}
