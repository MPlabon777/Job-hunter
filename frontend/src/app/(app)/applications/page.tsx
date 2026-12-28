"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { InMotion, useEasy } from "@/components/applying";
import { Empty, ErrorBox, Loading, Notice, PageHead, StatusBadge } from "@/components/ui";
import { useApi } from "@/components/useApi";
import { humanize, timeAgo } from "@/lib/format";
import type { AnswerProfile, Application } from "@/lib/types";

// "Needs you" is decided by the server (any pending approval, manual step, question or
// unconfirmed submission), so this list, the menu count and the job list always agree.
const GROUPS: { label: string; statuses: string[] }[] = [
  { label: "Needs you", statuses: ["pending_approval", "submission_uncertain"] },
  { label: "In preparation", statuses: ["discovered", "shortlisted", "analyzed", "materials_prepared", "ready_to_submit", "submitting", "failed"] },
  { label: "Applied", statuses: ["applied", "under_review", "interview", "offer"] },
  { label: "Closed", statuses: ["rejected", "withdrawn", "closed"] },
];

function ApplicationsInner() {
  const params = useSearchParams();
  const router = useRouter();
  const status = params.get("status") ?? "";
  const apps = useApi<Application[]>(status === "needs_you" ? "/applications?needs_you=true"
    : status ? `/applications?status_filter=${status}` : "/applications");
  const easy = useEasy();
  const answers = useApi<AnswerProfile>("/profile/answer-profile");

  // Already shown in the cards at the top.
  const above = new Set(status ? [] : easy.data?.items.map((i) => i.application_id));

  return (
    <>
      <PageHead title="Applications" sub="What needs you comes first, then everything you have applied to." actions={
        <select value={status} aria-label="Status" onChange={(e) => router.replace(e.target.value ? `/applications?status=${e.target.value}` : "/applications")}>
          <option value="">All statuses</option>
          <option value="needs_you">Needs you</option>
          {GROUPS.flatMap((g) => g.statuses).map((s) => <option key={s} value={s}>{humanize(s)}</option>)}
        </select>} />
      <ErrorBox error={apps.error ?? easy.error} />
      {!status && <InMotion easy={easy} onChanged={apps.reload} />}
      {answers.data && answers.data.answered < 10 && (
        <Notice>Fewer stops: answer the common questions once ({answers.data.answered} of {answers.data.total} saved), such as work authorization and relocation. <Link href="/answers">Answer them</Link></Notice>
      )}
      {apps.loading && !apps.data ? <Loading /> : !apps.data?.length ? (
        <Empty title="No applications yet">Pick a job from the <Link href="/">job list</Link> and press Apply.</Empty>
      ) : GROUPS.map((g) => {
        const rows = apps.data!.filter((a) => !above.has(a.id)).filter((a) => g.label === "Needs you"
          ? a.needs_you || g.statuses.includes(a.status)
          : !a.needs_you && g.statuses.includes(a.status));
        if (!rows.length) return null;
        return (
          <section key={g.label} className="card">
            <header className="card-head"><h2>{g.label} <span className="muted">({rows.length})</span></h2></header>
            <table className="table">
              <thead><tr><th>Job</th><th>Company</th><th>Status</th><th>Updated</th></tr></thead>
              <tbody>
                {rows.map((a) => (
                  <tr key={a.id}>
                    <td><Link href={`/applications/${a.id}`}>{a.job_title ?? "Job"}</Link></td>
                    <td>{a.company}</td>
                    <td><StatusBadge status={a.status} /></td>
                    <td className="muted">{timeAgo(a.updated_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        );
      })}
    </>
  );
}

export default function ApplicationsPage() {
  return <Suspense fallback={<Loading />}><ApplicationsInner /></Suspense>;
}
