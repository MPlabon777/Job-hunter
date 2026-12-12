"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { Card, Empty, ErrorBox, Loading, PageHead, StatusBadge } from "@/components/ui";
import { useApi } from "@/components/useApi";
import { dateTime, humanize, timeAgo } from "@/lib/format";
import type { AgentRun, AgentRunDetail } from "@/lib/types";

const AGENTS = ["search", "filtering", "research", "resume", "cover_letter", "application", "tracking", "notification"];

function duration(r: AgentRun): string {
  if (!r.started_at || !r.finished_at) return "";
  const ms = new Date(r.finished_at).getTime() - new Date(r.started_at).getTime();
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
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
