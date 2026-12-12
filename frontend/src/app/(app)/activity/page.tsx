"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { Card, Empty, ErrorBox, Loading, PageHead, StatusBadge } from "@/components/ui";
import { useApi } from "@/components/useApi";
import { dateTime, humanize, timeAgo } from "@/lib/format";
import type { AgentRun, AgentRunDetail, SystemHealth } from "@/lib/types";

const AGENTS = ["search", "filtering", "research", "resume", "cover_letter", "application", "tracking", "notification"];

function duration(r: AgentRun): string {
  if (!r.started_at || !r.finished_at) return "";
  const ms = new Date(r.finished_at).getTime() - new Date(r.started_at).getTime();
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
}

const WORKER_TEXT: Record<string, string> = {
  ok: "Background worker is running", stale: "Background worker has not checked in recently",
  unknown: "No background worker has checked in", inline: "Tasks run inside the API (no separate worker)",
};

function HealthCard() {
  const health = useApi<SystemHealth>("/system/health");
  if (health.error) return <ErrorBox error={health.error} />;
  if (!health.data) return null;
  const h = health.data;
  return (
    <Card title="System health" actions={<button className="btn btn-s" onClick={() => void health.reload()}>Refresh</button>}>
      <div className="row gap-s wrap small">
        <span><span className={`health-dot health-${h.status === "ok" ? "ok" : "degraded"}`} />Overall: {humanize(h.status)}</span>
        <span>Database: {h.database}</span>
        <span>Queue (Redis): {h.redis}</span>
        <span title={h.worker_heartbeat_age_seconds != null ? `Last heartbeat ${Math.round(h.worker_heartbeat_age_seconds)} s ago` : undefined}>{WORKER_TEXT[h.worker] ?? h.worker}</span>
      </div>
      {h.agents.length > 0 && (
        <table className="table small" style={{ marginTop: ".6rem" }}>
          <thead><tr><th>Agent</th><th>State</th><th>Last success</th><th>Last failure</th><th>24 h ok / failed</th><th>Running</th></tr></thead>
          <tbody>
            {h.agents.map((a) => (
              <tr key={a.agent}>
                <td>{humanize(a.agent)}</td>
                <td><span className={`health-dot health-${a.state}`} />{humanize(a.state)}</td>
                <td className="muted">{a.last_success_at ? timeAgo(a.last_success_at) : "–"}</td>
                <td className="muted">{a.last_failure_at ? timeAgo(a.last_failure_at) : "–"}</td>
                <td>{a.successes_24h} / {a.failures_24h}</td>
                <td>{a.running}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

function ActivityInner() {
  const params = useSearchParams();
  const router = useRouter();
  const agent = params.get("agent") ?? "";
  const selected = params.get("run");
  const runs = useApi<AgentRun[]>(`/agent-runs?limit=100${agent ? `&agent=${agent}` : ""}`);
  const detail = useApi<AgentRunDetail>(selected ? `/agent-runs/${selected}` : null);
  const go = (p: Record<string, string>) => {
    const q = new URLSearchParams({ ...(agent ? { agent } : {}), ...(selected ? { run: selected } : {}), ...p });
    for (const [k, v] of [...q]) if (!v) q.delete(k);
    router.replace(`/activity?${q}`);
  };

  return (
    <>
      <PageHead title="Agent activity" sub="Every agent run, what it did and why." actions={
        <select value={agent} aria-label="Agent" onChange={(e) => go({ agent: e.target.value, run: "" })}>
          <option value="">All agents</option>
          {AGENTS.map((a) => <option key={a} value={a}>{humanize(a)}</option>)}
        </select>} />
      <HealthCard />
      <ErrorBox error={runs.error} />
      <div className="grid-2 grid-wide-left">
        <Card>
          {runs.loading && !runs.data ? <Loading /> : !runs.data?.length ? <Empty title="No agent runs yet" /> : (
            <table className="table table-click">
              <thead><tr><th>Agent</th><th>Status</th><th>Started</th><th>Took</th><th>Tokens</th></tr></thead>
              <tbody>
                {runs.data.map((r) => (
                  <tr key={r.id} className={r.id === selected ? "selected" : ""} onClick={() => go({ run: r.id })}>
                    <td>{humanize(r.agent)}</td>
                    <td><StatusBadge status={r.status} /></td>
                    <td className="muted">{timeAgo(r.started_at)}</td>
                    <td className="muted">{duration(r)}</td>
                    <td className="muted">{r.tokens_in + r.tokens_out || "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
        <Card title={detail.data ? `${humanize(detail.data.agent)} run` : "Run details"}>
          {!selected ? <Empty title="Select a run" /> : !detail.data ? <Loading /> : (
            <div className="stack">
              <div className="small muted">{dateTime(detail.data.started_at)} · <StatusBadge status={detail.data.status} /></div>
              {detail.data.error && <div className="alert alert-error">{detail.data.error}</div>}
              <ol className="logs">
                {detail.data.logs.map((l, i) => (
                  <li key={i} className={`log log-${l.level}`}>
                    <span>{l.message}</span>
                    {Object.keys(l.data).length > 0 && <code className="small">{JSON.stringify(l.data)}</code>}
                  </li>
                ))}
              </ol>
              {Object.keys(detail.data.summary).length > 0 && (
                <details><summary className="small">Summary data</summary><pre className="small">{JSON.stringify(detail.data.summary, null, 2)}</pre></details>
              )}
            </div>
          )}
        </Card>
      </div>
    </>
  );
}

export default function ActivityPage() {
  return <Suspense fallback={<Loading />}><ActivityInner /></Suspense>;
}
