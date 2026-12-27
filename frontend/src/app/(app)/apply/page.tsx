"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { LikeButton, TonePicker } from "@/components/choices";
import { InboxItem } from "@/components/questions";
import { Badge, Card, Empty, ErrorBox, Loading, Notice, PageHead, ScoreBadge } from "@/components/ui";
import { useAction, useApi } from "@/components/useApi";
import { api } from "@/lib/api";
import { FRESHNESS, humanize, salary, timeAgo } from "@/lib/format";
import type { EasyApply, EasyItem, EasyMatch, EasyStarted, InboxQuestion } from "@/lib/types";

const POLL_MS = 3000;

export default function EasyApplyPage() {
  const page = useApi<EasyApply>("/easy-apply");
  const inbox = useApi<InboxQuestion[]>("/profile/questions");
  const action = useAction();
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [notes, setNotes] = useState<string[]>([]);
  const d = page.data;
  const working = d?.items.filter((i) => i.stage === "working").length ?? 0;
  const reloadPage = page.reload;
  const reloadInbox = inbox.reload;

  // Keep watching while the agents work; a phone that was locked catches up when it wakes.
  useEffect(() => {
    const refresh = () => { if (!document.hidden) { void reloadPage(); void reloadInbox(); } };
    const timer = working ? setInterval(refresh, POLL_MS) : undefined;
    document.addEventListener("visibilitychange", refresh);
    return () => { clearInterval(timer); document.removeEventListener("visibilitychange", refresh); };
  }, [working, reloadPage, reloadInbox]);

  if (!d) return page.error ? <ErrorBox error={page.error} /> : <Loading />;

  const reload = async () => { await Promise.all([page.reload(), inbox.reload()]); };
  const left = Math.max(0, d.daily_limit - d.used_today);
  const blocked = d.paused || d.mode === "research_only" || !d.has_verified_facts;
  const oneTap = d.matches.filter((m) => m.one_tap);
  const chosen = oneTap.filter((m) => picked.has(m.job_id)).map((m) => m.job_id);
  const top = oneTap.slice(0, Math.min(5, left)).map((m) => m.job_id);

  const apply = async (ids: string[]) => {
    const r = await action.run(() => api<EasyStarted>("/easy-apply", { body: { job_ids: ids } }));
    if (!r) return;
    const name = (id: string) => d.matches.find((m) => m.job_id === id)?.title
      ?? d.items.find((i) => i.job_id === id)?.title ?? "A job";
    setNotes(r.skipped.map((s) => `${name(s.job_id)}: ${s.reason}`));
    setPicked(new Set());
    await reload();
    window.scrollTo({ top: 0, behavior: "smooth" });
  };
  const dismiss = async (m: EasyMatch) => {
    await action.run(() => api(`/jobs/${m.job_id}/state`, { method: "PATCH", body: { state: "dismissed" } }));
    await page.reload();
  };
  const like = async (m: EasyMatch) => {
    await action.run(() => api(`/jobs/${m.job_id}/state`, { method: "PATCH", body: { state: m.liked ? "new" : "shortlisted" } }));
    await page.reload();
  };
  const setTone = async (tone: string) => {
    await action.run(() => api("/preferences", { method: "PUT", body: { cover_letter_tone: tone } }));
    await page.reload();
  };
  const turnOn = async () => {
    await action.run(() => api("/automation", { method: "PUT", body: { automation_mode: "assisted" } }));
    window.dispatchEvent(new Event("automation-changed"));
    await page.reload();
  };
  const byHandDone = async (i: EasyItem) => {
    await action.run(() => api(`/applications/${i.application_id}/status`, { method: "PATCH", body: { status: "applied" } }));
    await page.reload();
  };
  const skip = async (i: EasyItem) => {
    await action.run(() => api(`/easy-apply/${i.application_id}/skip`, { method: "POST" }));
    await reload();
  };
  const toggle = (id: string) => setPicked((cur) => {
    const next = new Set(cur);
    if (!next.delete(id)) next.add(id);
    return next;
  });

  const at = (...stages: string[]) => d.items.filter((i) => stages.includes(i.stage));
  const review = at("review", "documents");
  const attention = at("by_hand", "unconfirmed", "stopped");
  const sent = at("sent");

  return (
    <div className="easy">
      <PageHead title="Easy apply" sub={d.sends_unseen
        ? "Pick jobs and tap Apply. Each application is written, filled in and sent for you."
        : "Pick jobs and tap Apply. Each application is written and filled in for you, and nothing is sent until you check it and tap Send."} />
      <ErrorBox error={action.error ?? page.error} />
      {notes.length > 0 && <Notice tone="warn">{notes.map((n) => <div key={n}>{n}</div>)}</Notice>}
      {!d.has_verified_facts && (
        <Notice tone="warn">First upload your resume and confirm what it says. <Link href="/profile">Go to profile</Link></Notice>
      )}
      {d.mode === "research_only" && (
        <Notice>
          <p>Applying is off: your account only searches and scores jobs. Turn it on to have forms filled in for you. You still approve each one before it is sent.</p>
          <button className="btn btn-primary" disabled={action.busy} onClick={() => void turnOn()}>Turn on applying</button>
        </Notice>
      )}
      {d.paused && <Notice tone="warn">Everything is paused. Press Resume automation at the top to apply.</Notice>}
      {!d.live_submission_enabled && d.mode !== "research_only" && (
        <Notice tone="warn">Sending to real employer sites is switched off on this server, so only practice jobs can be sent. <Link href="/automation">See automation</Link></Notice>
      )}

      <div className="easy-counts" aria-live="polite">
        <span><strong>{working}</strong> in progress</span>
        <span><strong>{review.length}</strong> to check</span>
        <span><strong>{sent.length}</strong> sent (24 h)</span>
        <span><strong>{left}</strong> left today</span>
      </div>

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

      {inbox.data && inbox.data.length > 0 && (
        <Card title={`Questions for you (${inbox.data.length})`} className="card-highlight">
          <p className="small muted">Answer once. It is saved for every form that asks the same, and the waiting application carries on.</p>
          {inbox.data.map((q) => <InboxItem key={q.id} q={q} onSaved={reload} />)}
        </Card>
      )}

      {working > 0 && (
        <Card title={`Applying (${working})`}>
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
                {i.stage === "by_hand" && <button className="btn btn-s" disabled={action.busy} onClick={() => void byHandDone(i)}>I applied</button>}
                {i.stage === "unconfirmed" && <Link className="btn btn-s" href={`/applications/${i.application_id}`}>Check</Link>}
                {i.can_retry && <button className="btn btn-s" disabled={action.busy || blocked} onClick={() => void apply([i.job_id])}>Try again</button>}
                {i.stage !== "unconfirmed" && <button className="btn btn-s btn-ghost" disabled={action.busy} onClick={() => void skip(i)}>Skip job</button>}
              </Item>
            ))}
          </ul>
        </Card>
      )}

      <section className="stack">
        <div className="row between wrap gap-s">
          <h2>Best matches for you</h2>
          {top.length > 1 && !blocked && (
            <button className="btn btn-s" onClick={() => setPicked(new Set(top))}>Select top {top.length}</button>
          )}
        </div>
        {d.matches.length > 0 && (
          <label className="tone-pick">Cover letter tone
            <TonePicker value={d.cover_letter_tone} disabled={action.busy} onChange={(t) => void setTone(t)} /></label>
        )}
        {d.matches.length === 0 ? (
          <Card><Empty title="No new matches right now">
            Jobs show up here when they are recent and score above your minimum. <Link href="/preferences">Change what you are looking for</Link> or <Link href="/jobs">browse all jobs</Link>.
          </Empty></Card>
        ) : d.matches.map((m) => (
          <MatchCard key={m.job_id} m={m} picked={picked.has(m.job_id)} disabled={blocked || action.busy || left === 0}
            onToggle={() => toggle(m.job_id)} onApply={() => void apply([m.job_id])} onDismiss={() => void dismiss(m)} onLike={() => void like(m)} />
        ))}
        {d.more_matches > 0 && <p className="small muted">{d.more_matches} more on the <Link href="/jobs">Jobs page</Link>.</p>}
        {left === 0 && d.matches.length > 0 && <p className="small muted">Today&apos;s limit of {d.daily_limit} is used up. <Link href="/automation">Change the limit</Link></p>}
      </section>

      {sent.length > 0 && (
        <Card title={`Sent in the last 24 hours (${sent.length})`}>
          <ul className="easy-items">
            {sent.map((i) => <Item key={i.application_id} item={i}><Badge tone="good">Sent</Badge></Item>)}
          </ul>
        </Card>
      )}

      {chosen.length > 0 && !blocked && (
        <div className="easy-bar">
          <button className="btn btn-ghost" onClick={() => setPicked(new Set())}>Clear</button>
          <button className="btn btn-primary btn-big" disabled={action.busy} onClick={() => void apply(chosen)}>
            {action.busy ? "Starting…" : `Apply to ${chosen.length} job${chosen.length === 1 ? "" : "s"}`}</button>
        </div>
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

function MatchCard({ m, picked, disabled, onToggle, onApply, onDismiss, onLike }: {
  m: EasyMatch; picked: boolean; disabled: boolean;
  onToggle: () => void; onApply: () => void; onDismiss: () => void; onLike: () => void;
}) {
  const mode = humanize(m.remote_type);
  const stated = m.location?.toLowerCase().replace("on-site", "onsite").includes(mode.toLowerCase());
  const facts = [m.company, m.location, stated ? null : mode, salary(m.salary_min, m.salary_max, m.salary_currency)];
  return (
    <article className={`easy-match ${picked ? "easy-picked" : ""}`}>
      <div className="row gap-m">
        {m.one_tap && <input type="checkbox" className="easy-check" aria-label={`Select ${m.title} at ${m.company}`}
          checked={picked} disabled={disabled} onChange={onToggle} />}
        <div className="grow">
          <Link href={`/jobs/${m.job_id}`} className="job-title">{m.title}</Link>
          <div className="small muted">{facts.filter(Boolean).join(" · ")}</div>
        </div>
        <ScoreBadge score={m.score} />
      </div>
      <div className="tags">
        <Badge tone={m.freshness === "last_24h" ? "good" : "none"}>{FRESHNESS[m.freshness] ?? m.freshness}</Badge>
        {m.matched.slice(0, 4).map((s) => <span key={s} className="tag tag-have">✓ {s}</span>)}
        {m.not_shown.slice(0, 2).map((s) => <span key={s} className="tag" title="Asked for, but not in your verified profile">{s}: not in your profile</span>)}
      </div>
      {m.like_reasons.length > 0 && <p className="small muted">Moved up because you like {m.like_reasons.join(", ")}.</p>}
      {!m.one_tap && <p className="small muted">{m.by_hand_reason}</p>}
      <div className="row gap-s">
        {m.one_tap
          ? <button className="btn btn-primary" disabled={disabled} onClick={onApply} aria-label={`Apply to ${m.title} at ${m.company}`}>Apply</button>
          : <a className="btn" href={m.apply_url} target="_blank" rel="noopener noreferrer">Apply on their site ↗</a>}
        <LikeButton liked={m.liked} name={`${m.title} at ${m.company}`} onClick={onLike} />
        <button className="btn btn-ghost" onClick={onDismiss} aria-label={`Not interested in ${m.title} at ${m.company}`}>Not interested</button>
      </div>
    </article>
  );
}
