"use client";

import { useState } from "react";
import { Bar, Card, Empty, ErrorBox, Loading, PageHead, Stat } from "@/components/ui";
import { useApi } from "@/components/useApi";
import { humanize } from "@/lib/format";
import type { Summary } from "@/lib/types";

function Bars({ data, order }: { data: Record<string, number>; order?: string[] }) {
  const keys = order ? order.filter((k) => k in data) : Object.keys(data);
  if (!keys.length) return <Empty title="No data yet" />;
  const max = Math.max(...keys.map((k) => data[k]));
  return <div>{keys.map((k) => <Bar key={k} label={humanize(k)} value={data[k]} max={max} />)}</div>;
}

export default function ReportsPage() {
  const [days, setDays] = useState(30);
  const s = useApi<Summary>(`/reports/summary?days=${days}`);
  const d = s.data;
  return (
    <>
      <PageHead title="Reports" sub="How your search is going." actions={
        <select value={days} aria-label="Period" onChange={(e) => setDays(Number(e.target.value))}>
          <option value={7}>Last 7 days</option><option value={30}>Last 30 days</option><option value={90}>Last 90 days</option>
        </select>} />
      <ErrorBox error={s.error} />
      {!d ? <Loading /> : (
        <>
          <div className="stats">
            <Stat label="Jobs discovered" value={d.jobs_discovered} />
            <Stat label="Average match score" value={d.average_score ?? "–"} />
            <Stat label="Applications submitted" value={d.applications_submitted} />
            <Stat label="LLM tokens used" value={(d.tokens.input + d.tokens.output).toLocaleString()} />
          </div>
          <div className="grid-2">
            <Card title="Match quality"><Bars data={d.matches_by_category} order={["highly_relevant", "moderately_relevant", "low_relevance", "rejected"]} /></Card>
            <Card title="Score distribution">
              <Bars data={Object.fromEntries(Object.entries(d.score_histogram).map(([k, v]) => [`${Number(k)}–${Number(k) + 9}`, v]))} />
            </Card>
            <Card title="Application pipeline"><Bars data={d.applications_by_status} /></Card>
            <Card title="Agent runs"><Bars data={d.agent_runs_by_agent} /></Card>
          </div>
        </>
      )}
    </>
  );
}
