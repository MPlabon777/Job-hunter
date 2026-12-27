"use client";

import Link from "next/link";
import { useState } from "react";
import { Card, Empty, ErrorBox, Loading, PageHead, ScoreBadge } from "@/components/ui";
import { useAction, useApi } from "@/components/useApi";
import { api } from "@/lib/api";
import { money } from "@/lib/pay";
import type { CompanyRow } from "@/lib/types";

export default function CompaniesPage() {
  const rows = useApi<CompanyRow[]>("/companies");
  const action = useAction();
  const [q, setQ] = useState("");
  const follow = async (c: CompanyRow) => {
    await action.run(() => c.followed
      ? api(`/watchlist/${c.id}`, { method: "DELETE" })
      : api(`/companies/${c.id}/follow`, { method: "PUT" }));
    await rows.reload();
  };
  const shown = (rows.data ?? []).filter((c) => c.name.toLowerCase().includes(q.trim().toLowerCase()));
  return (
    <>
      <PageHead title="Companies" sub="Who is hiring for the jobs you want. Follow a company to search its own job board every time." />
      <ErrorBox error={action.error ?? rows.error} />
      <Card>
        <input placeholder="Search companies" aria-label="Search companies" value={q} onChange={(e) => setQ(e.target.value)} />
        {!rows.data ? <Loading /> : !shown.length ? <Empty title="No companies found" /> : (
          <ul className="easy-items">
            {shown.map((c) => (
              <li key={c.id}>
                <div className="row gap-m grow">
                  <ScoreBadge score={c.best_score} />
                  <div className="grow">
                    <strong>{c.name}</strong>
                    <div className="small muted">{c.open_jobs} open job{c.open_jobs === 1 ? "" : "s"}{c.median_pay ? ` · typical pay ${money(c.median_pay)}` : ""}</div>
                  </div>
                </div>
                <div className="row gap-s">
                  {c.open_jobs > 0 && <Link className="btn btn-s" href={`/jobs?company_id=${c.id}&company=${encodeURIComponent(c.name)}`}>See jobs</Link>}
                  {(c.can_follow || c.followed) && <button className="btn btn-s" aria-pressed={c.followed} aria-label={`Follow ${c.name}`} disabled={action.busy} onClick={() => void follow(c)}>{c.followed ? "✓ Following" : "Follow"}</button>}
                </div>
              </li>
            ))}
          </ul>
        )}
        <p className="small muted">The number is your best match score there. Companies without a Follow button have no job board the app can read directly.</p>
      </Card>
    </>
  );
}
