"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { InboxItem } from "@/components/questions";
import { Badge, Card, ErrorBox, Notice } from "@/components/ui";
import { useAction, useApi } from "@/components/useApi";
import { api } from "@/lib/api";
import { timeAgo } from "@/lib/format";
import type { EasyApply, EasyItem, EasyStarted, InboxQuestion } from "@/lib/types";

const POLL_MS = 3000;

/** Where every current application stands, refreshed while the agents work. */
export function useEasy() {
  const page = useApi<EasyApply>("/easy-apply");
  const inbox = useApi<InboxQuestion[]>("/profile/questions");
  const working = page.data?.items.filter((i) => i.stage === "working").length ?? 0;
  const reloadPage = page.reload;
  const reloadInbox = inbox.reload;
  // A phone that was locked catches up when it wakes.
  useEffect(() => {
    const refresh = () => { if (!document.hidden) { void reloadPage(); void reloadInbox(); } };
    const timer = working ? setInterval(refresh, POLL_MS) : undefined;
    document.addEventListener("visibilitychange", refresh);
    return () => { clearInterval(timer); document.removeEventListener("visibilitychange", refresh); };
  }, [working, reloadPage, reloadInbox]);
  return {
    data: page.data, error: page.error, questions: inbox.data ?? [], working,
    reload: async () => { await Promise.all([reloadPage(), reloadInbox()]); },
  };
}

type Block = { why: "resume" | "off" | "paused"; ids: string[]; check: string[] };

/** Starting applications. Whatever is in the way is explained at the moment of the tap. */
export function useApply(easy: ReturnType<typeof useEasy>, nameOf: (id: string) => string, onStarted: () => Promise<void>) {
  const action = useAction();
  const [block, setBlock] = useState<Block | null>(null);
  const [started, setStarted] = useState<{ names: string[]; checked: number } | null>(null);
  const [skipped, setSkipped] = useState<string[]>([]);

  const send = async (ids: string[], check: string[]): Promise<boolean> => {
    const r = await action.run(() => api<EasyStarted>("/easy-apply", { body: { job_ids: ids, check } }));
    if (!r) return false;
    setSkipped(r.skipped.map((s) => `${nameOf(s.job_id)}: ${s.reason}`));
    setStarted(r.started.length ? { names: r.started.map(nameOf), checked: easy.data?.sends_unseen ? r.review_first.length : r.started.length } : null);
    await Promise.all([easy.reload(), onStarted()]);
    return true;
  };
  /** Start these jobs; the ones in `check` wait for Send whatever the mode is. */
  const apply = async (ids: string[], check: string[] = []): Promise<boolean> => {
    const d = easy.data;
    if (!d) return false;
    setStarted(null); setSkipped([]); setBlock(null);
    const why = !d.has_verified_facts ? "resume" : d.mode === "research_only" ? "off" : d.paused ? "paused" : null;
    if (!why) return send(ids, check);
    setBlock({ why, ids, check });
    return true;
  };
  const unblock = async () => {
    if (!block) return;
    const done = await action.run(() => block.why === "off"
      ? api("/automation", { method: "PUT", body: { automation_mode: "assisted" } })
      : api("/automation/resume", { method: "POST" }));
    if (done === undefined) return;
    window.dispatchEvent(new Event("automation-changed"));
    setBlock(null);
    await send(block.ids, block.check);
  };

  const notices = (
    <div aria-live="polite" className="stack notices">
      <ErrorBox error={action.error} />
      {block?.why === "resume" && (
        <Notice tone="warn">Add your resume first, so the application can be written from it. <Link href="/profile">Add my resume</Link></Notice>
      )}
      {block?.why === "off" && (
        <Notice>
          <p>Applying is switched off. Turn it on and Job-Hunter fills in the form for you. You check every application before it is sent.</p>
          <button className="btn btn-primary" disabled={action.busy} onClick={() => void unblock()}>Turn on and apply</button>
        </Notice>
      )}
      {block?.why === "paused" && (
        <Notice tone="warn">
          <p>Everything is paused.</p>
          <button className="btn btn-primary" disabled={action.busy} onClick={() => void unblock()}>Resume and apply</button>
        </Notice>
      )}
      {started && (
        <Notice tone="good">
          <strong>Applying to {started.names.length === 1 ? started.names[0] : `${started.names.length} jobs`}.</strong>{" "}
          {started.checked === started.names.length ? "The form is being filled in now. Nothing is sent until you check it."
            : started.checked === 0 ? "It is sent as soon as the form is filled in."
              : `${started.names.length - started.checked} will be sent as soon as the form is filled in. ${started.checked} will wait for your check.`}{" "}
          <Link href="/applications">Follow it in Applications</Link>
        </Notice>
      )}
      {skipped.length > 0 && <Notice tone="warn">{skipped.map((n) => <div key={n}>{n}</div>)}</Notice>}
    </div>
  );
  return { apply, busy: action.busy, notices };
}

/** Applications in motion: what to check, what to answer, and what the agents are doing. */
export function InMotion({ easy, onChanged }: { easy: ReturnType<typeof useEasy>; onChanged: () => Promise<void> }) {
  const reload = async () => { await Promise.all([easy.reload(), onChanged()]); };
  const { apply, busy, notices } = useApply(easy, (id) => easy.data?.items.find((i) => i.job_id === id)?.title ?? "A job", reload);
  const action = useAction();
  const d = easy.data;
  // The list below this one shows the same applications: refresh it when one moves on.
  const stages = d?.items.map((i) => i.application_id + i.stage).join() ?? "";
  const changed = useRef(onChanged);
  changed.current = onChanged;
  useEffect(() => { if (stages) void changed.current(); }, [stages]);
  if (!d) return null;
  const at = (...stages: string[]) => d.items.filter((i) => stages.includes(i.stage));
  const review = at("review", "documents");
  const attention = at("by_hand", "unconfirmed", "stopped");
  const sent = at("sent");
  const act = async (fn: () => Promise<unknown>) => { await action.run(fn); await reload(); };

  return (
    <div className="easy in-motion">
      {notices}
      <ErrorBox error={action.error} />
      {review.length > 0 && (
        <Card title={`Ready for you to check (${review.length})`} className="card-highlight">
          <ul className="easy-items">
            {review.map((i) => (
              <Item key={i.application_id} item={i}>
                <Link className="btn btn-primary" href={i.stage === "review" ? `/apply/${i.application_id}` : `/applications/${i.application_id}`}>
                  {i.stage === "review" ? "Check and send" : "Review documents"}</Link>
              </Item>
            ))}
          </ul>
        </Card>
      )}
      {easy.questions.length > 0 && (
        <Card title={`Questions for you (${easy.questions.length})`} className="card-highlight">
          <p className="small muted">Answer once. It is saved for every form that asks the same, and the waiting application carries on.</p>
          {easy.questions.map((q) => <InboxItem key={q.id} q={q} onSaved={reload} />)}
        </Card>
      )}
      {easy.working > 0 && (
        <Card title={`Applying (${easy.working})`}>
          <p className="small muted">You can close this page. The work carries on without it.</p>
          <ul className="easy-items">
            {at("working").map((i) => <Item key={i.application_id} item={i}><span className="spinner" role="status" aria-label="Working" /></Item>)}
          </ul>
        </Card>
      )}
      {attention.length > 0 && (
        <Card title={`Needs a look (${attention.length})`}>
          <ul className="easy-items">
            {attention.map((i) => (
              <Item key={i.application_id} item={i}>
                {i.stage === "by_hand" && i.url && <a className="btn btn-s" href={i.url} target="_blank" rel="noopener noreferrer">Open the form ↗</a>}
                {i.stage === "by_hand" && <button className="btn btn-s" disabled={action.busy} onClick={() => void act(() => api(`/applications/${i.application_id}/status`, { method: "PATCH", body: { status: "applied" } }))}>I applied</button>}
                {i.stage === "unconfirmed" && <Link className="btn btn-s" href={`/applications/${i.application_id}`}>Check</Link>}
                {i.can_retry && <button className="btn btn-s" disabled={busy} onClick={() => void apply([i.job_id])}>Try again</button>}
                {i.stage !== "unconfirmed" && <button className="btn btn-s btn-ghost" disabled={action.busy} onClick={() => void act(() => api(`/easy-apply/${i.application_id}/skip`, { method: "POST" }))}>Skip job</button>}
              </Item>
            ))}
          </ul>
        </Card>
      )}
      {sent.length > 0 && (
        <Card title={`Sent in the last 24 hours (${sent.length})`}>
          <ul className="easy-items">
            {sent.map((i) => <Item key={i.application_id} item={i}><Badge tone="good">Sent</Badge></Item>)}
          </ul>
        </Card>
      )}
    </div>
  );
}

function Item({ item, children }: { item: EasyItem; children: React.ReactNode }) {
  return (
    <li>
      <div className="grow">
        <Link href={`/applications/${item.application_id}`} className="job-title">{item.title}</Link>
        <div className="small muted">{item.company} · {timeAgo(item.updated_at)}</div>
        {item.detail && <div className="small">{item.detail}</div>}
      </div>
      <div className="row gap-s wrap">{children}</div>
    </li>
  );
}
