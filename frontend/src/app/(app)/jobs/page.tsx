"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useMemo, useState } from "react";
import { Badge, Card, Empty, ErrorBox, Loading, PageHead, ScoreBadge } from "@/components/ui";
import { useAction, useApi } from "@/components/useApi";
import { api } from "@/lib/api";
import { FRESHNESS, humanize, salary } from "@/lib/format";
import type { Job } from "@/lib/types";

function JobsInner() {
  const params = useSearchParams();
  const router = useRouter();
  const [q, setQ] = useState(params.get("q") ?? "");
  const sort = params.get("sort") ?? "score";
  const state = params.get("state") ?? "";
  const remote = params.get("remote_type") ?? "";
  const days = params.get("posted_within_days") ?? "";
  const query = useMemo(() => {
    const p = new URLSearchParams({ sort, limit: "100" });
    if (params.get("q")) p.set("q", params.get("q")!);
    if (state) p.set("state", state);
    if (remote) p.set("remote_type", remote);
    if (days) p.set("posted_within_days", days);
    return `/jobs?${p}`;
  }, [params, sort, state, remote, days]);
  const jobs = useApi<Job[]>(query);
  const action = useAction();

  const setParam = (key: string, value: string) => {
    const p = new URLSearchParams(params.toString());
    if (value) p.set(key, value); else p.delete(key);
    router.replace(`/jobs?${p}`);
  };
  const setState = async (job: Job, value: string) => {
    await action.run(() => api(`/jobs/${job.id}/state`, { method: "PATCH", body: { state: value } }));
    await jobs.reload();
  };
  const search = async () => {
    await action.run(() => api("/searches", { method: "POST" }));
    await jobs.reload();
  };

  return (
    <>
      <PageHead title="Jobs" sub="Discovered from employer boards and permitted job feeds, newest and best first."
        actions={<button className="btn btn-primary" disabled={action.busy} onClick={() => void search()}>
          {action.busy ? "Working…" : "Search now"}</button>} />
      <Card>
        <form className="filters" onSubmit={(e) => { e.preventDefault(); setParam("q", q); }}>
          <input placeholder="Search title or company" value={q} onChange={(e) => setQ(e.target.value)} />
          <select value={sort} onChange={(e) => setParam("sort", e.target.value)} aria-label="Sort">
            <option value="score">Best match</option>
            <option value="posted">Newest posting</option>
            <option value="discovered">Recently discovered</option>
          </select>
          <select value={state} onChange={(e) => setParam("state", e.target.value)} aria-label="State">
            <option value="">New and shortlisted</option>
            <option value="shortlisted">Shortlisted</option>
            <option value="dismissed">Dismissed</option>
          </select>
          <select value={remote} onChange={(e) => setParam("remote_type", e.target.value)} aria-label="Work mode">
            <option value="">Any work mode</option>
            <option value="remote">Remote</option><option value="hybrid">Hybrid</option>
            <option value="onsite">On-site</option>
          </select>
          <select value={days} onChange={(e) => setParam("posted_within_days", e.target.value)} aria-label="Posted">
            <option value="">Any time</option><option value="1">Last 24 hours</option>
            <option value="3">Last 3 days</option><option value="7">Last 7 days</option>
          </select>
        </form>
      </Card>
      <ErrorBox error={action.error ?? jobs.error} />
      {jobs.loading && !jobs.data ? <Loading /> : !jobs.data?.length ? (
        <Empty title="No jobs match">Try another filter, or run a search.</Empty>
      ) : (
        <div className="job-list">
          {jobs.data.map((j) => (
            <article key={j.id} className="job-row">
              <ScoreBadge score={j.match_score} category={j.match_category} />
              <div className="job-main">
                <Link href={`/jobs/${j.id}`} className="job-title">{j.title}</Link>
                <div className="muted small">
                  {[j.company, j.location, humanize(j.remote_type), humanize(j.employment_type),
                    salary(j.salary_min, j.salary_max, j.salary_currency)].filter(Boolean).join(" · ")}
                </div>
                <div className="tags">
                  {j.required_skills.slice(0, 6).map((s) => <span key={s} className="tag">{s}</span>)}
                </div>
              </div>
              <div className="job-side">
                <Badge tone={j.freshness === "last_24h" ? "good" : "none"}>{FRESHNESS[j.freshness] ?? j.freshness}</Badge>
                <span className="muted small">{j.source}</span>
                {j.attribution && <span className="muted small">{j.attribution}</span>}
                <div className="row gap-s">
                  {j.state !== "shortlisted" && <button className="btn btn-s" onClick={() => void setState(j, "shortlisted")}>Shortlist</button>}
                  {j.state !== "dismissed" && <button className="btn btn-s btn-ghost" onClick={() => void setState(j, "dismissed")}>Dismiss</button>}
                </div>
              </div>
            </article>
          ))}
        </div>
      )}
    </>
  );
}

export default function JobsPage() {
  return <Suspense fallback={<Loading />}><JobsInner /></Suspense>;
}
