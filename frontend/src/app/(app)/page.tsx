"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";
import { useApply, useEasy } from "@/components/applying";
import { jobFacts, JobPanel } from "@/components/job-panel";
import { Badge, Card, Empty, ErrorBox, Loading, Notice, ScoreBadge } from "@/components/ui";
import { useAction, useApi } from "@/components/useApi";
import { api } from "@/lib/api";
import { type Filters, filterJobs, NO_FILTERS, postedLabel } from "@/lib/feed";
import { salary, timeAgo, toList } from "@/lib/format";
import type { Feed, FeedJob } from "@/lib/types";

const SAVED = "job-list-filters";
const PLACE = "job-list-place";
const AT_ONCE = 20;  // the most one tap may start
const WIDE = "(min-width: 1000px)";
const SEARCH_POLL_MS = 4000;
const SEARCH_WAIT_MS = 5 * 60_000;

function JobsInner() {
  const params = useSearchParams();
  const company = params.get("company_id");
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const hidden = filters.show === "hidden";
  const query = new URLSearchParams({ ...(company && { company_id: company }), ...(hidden && { hidden: "true" }) }).toString();
  const feed = useApi<Feed>(`/easy-apply/jobs${query && `?${query}`}`);
  const easy = useEasy();
  const action = useAction();
  const looking = useAction();
  const [undo, setUndo] = useState<FeedJob | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [waiting, setWaiting] = useState<{ since: string | null; until: number } | null>(null);

  // The last filters are kept on this device. Read after the first render, which has no storage.
  useEffect(() => {
    try { setFilters({ ...NO_FILTERS, ...JSON.parse(localStorage.getItem(SAVED) ?? "{}") }); } catch { /* start clean */ }
  }, []);
  const filter = (change: Partial<Filters>) => {
    const next = { ...filters, ...change };
    setFilters(next);
    localStorage.setItem(SAVED, JSON.stringify(next));
  };

  // A search runs in the background: look again until its results are in.
  const last = feed.data?.last_search ?? null;
  const reloadFeed = feed.reload;
  const finished = waiting !== null && last !== null && last.at !== waiting.since && !last.running;
  useEffect(() => {
    if (!waiting) return;
    if (finished) { setWaiting(null); return; }
    const timer = setInterval(() => {
      if (Date.now() > waiting.until) setWaiting(null); else void reloadFeed();
    }, SEARCH_POLL_MS);
    return () => clearInterval(timer);
  }, [waiting, finished, reloadFeed]);

  // Coming back from a job on a phone lands where the list was left.
  const loaded = feed.data !== null;
  useEffect(() => {
    const y = Number(sessionStorage.getItem(PLACE));
    if (!loaded || !y) return;
    sessionStorage.removeItem(PLACE);
    requestAnimationFrame(() => window.scrollTo({ top: y }));
  }, [loaded]);

  const all = useMemo(() => feed.data?.jobs ?? [], [feed.data]);
  const shown = useMemo(() => filterJobs(all, filters), [all, filters]);
  const nameOf = (id: string) => { const j = all.find((x) => x.job_id === id); return j ? `${j.title} at ${j.company}` : "A job"; };
  const { apply, busy, notices } = useApply(easy, nameOf, reloadFeed);

  if (!feed.data) return feed.error ? <ErrorBox error={feed.error} /> : <Loading />;
  const d = easy.data;
  const fits = shown.filter((j) => !j.outside.length);
  const rest = shown.filter((j) => j.outside.length);
  const current = shown.find((j) => j.job_id === selected) ?? shown[0] ?? null;
  const chosen = shown.filter((j) => j.one_tap && picked.has(j.job_id)).map((j) => j.job_id).slice(0, AT_ONCE);
  const toCheck = d?.items.filter((i) => ["review", "documents"].includes(i.stage)).length ?? 0;
  const searching = waiting !== null || looking.busy || Boolean(last?.running);
  const filtered = JSON.stringify(filters) !== JSON.stringify(NO_FILTERS);

  const search = async () => {
    const since = last?.at ?? null;
    if (await looking.run(() => api("/searches", { method: "POST" })) === undefined) return;
    setWaiting({ since, until: Date.now() + SEARCH_WAIT_MS });
    await reloadFeed();
  };
  const setState = async (j: FeedJob, state: string) => {
    const ok = await action.run(() => api(`/jobs/${j.job_id}/state`, { method: "PATCH", body: { state } }));
    if (ok !== undefined) setUndo(state === "dismissed" ? j : null);
    await reloadFeed();
  };
  const start = async (ids: string[], reviewFirst = false) => {
    window.scrollTo({ top: 0, behavior: "smooth" });
    // What the list shows as outside the rules is promised a check, whatever changed since.
    const outside = ids.filter((id) => all.find((j) => j.job_id === id)?.outside.length);
    if (await apply(ids, reviewFirst ? ids : outside)) setPicked(new Set());
  };
  const toggle = (id: string) => setPicked((cur) => {
    const next = new Set(cur);
    if (!next.delete(id) && next.size < AT_ONCE) next.add(id);
    return next;
  });
  const open = (e: React.MouseEvent, id: string) => {
    if (e.metaKey || e.ctrlKey) return;
    if (!window.matchMedia(WIDE).matches) {  // a phone opens the job's own page
      sessionStorage.setItem(PLACE, String(window.scrollY));
      return;
    }
    e.preventDefault();
    setSelected(id);
  };
  const card = (j: FeedJob) => (
    <JobCard key={j.job_id} j={j} current={current?.job_id === j.job_id} picked={picked.has(j.job_id)}
      onPick={hidden ? undefined : () => toggle(j.job_id)} onOpen={(e) => open(e, j.job_id)} />
  );

  return (
    <div className="feed">
      <div className="page-head">
        <div>
          <h1>Jobs for you</h1>
          <p className="muted small">
            {searching ? "Looking for new jobs. This can take a few minutes." : last
              ? `Last search ${timeAgo(last.at)}: ${last.seen.toLocaleString()} postings read, ${last.new} new for you.${last.errors ? " Some sources did not answer." : ""}`
              : "No search has run yet."}
          </p>
        </div>
        {feed.data.titles.length > 0 && (
          <button className="btn" disabled={searching} onClick={() => void search()}>{searching ? "Searching…" : "Find new jobs"}</button>
        )}
      </div>
      <ErrorBox error={action.error ?? looking.error ?? feed.error ?? easy.error} />
      {(feed.data.titles.length === 0 || (d && !d.has_verified_facts)) && (
        <Setup titles={feed.data.titles} hasResume={d?.has_verified_facts ?? false} onTitles={async () => { await reloadFeed(); await search(); }} />
      )}
      {(toCheck > 0 || easy.questions.length > 0) && (
        <Notice>
          <strong>Your turn:</strong> {[
            toCheck > 0 && `${toCheck} application${toCheck === 1 ? "" : "s"} ready to check and send`,
            easy.questions.length > 0 && `${easy.questions.length} question${easy.questions.length === 1 ? "" : "s"} to answer`,
          ].filter(Boolean).join(", ")}. <Link href="/applications">Go to Applications</Link>
        </Notice>
      )}
      {notices}
      {undo && (
        <Notice>
          <strong>{undo.title}</strong> is hidden. Similar jobs move down your list.{" "}
          <button className="link" onClick={() => void setState(undo, "new")}>Undo</button>
        </Notice>
      )}

      {(all.length > 0 || filtered) && (
        <form className="feed-filters" onSubmit={(e) => e.preventDefault()}>
          <input type="search" aria-label="Search these jobs" placeholder="Search title, company, place or skill" value={filters.q} onChange={(e) => filter({ q: e.target.value })} />
          <div className="feed-selects">
          <select aria-label="Show" value={filters.show} onChange={(e) => filter({ show: e.target.value as Filters["show"] })}>
            <option value="all">All jobs</option><option value="fits">Inside my rules</option><option value="liked">Liked</option><option value="hidden">Not interested</option>
          </select>
          <select aria-label="Posted" value={filters.days} onChange={(e) => filter({ days: e.target.value })}>
            <option value="">Any date</option><option value="1">Last 24 hours</option><option value="4">Last 4 days</option>
            <option value="7">Last 7 days</option><option value="14">Last 14 days</option>
          </select>
          <select aria-label="Work mode" value={filters.mode} onChange={(e) => filter({ mode: e.target.value })}>
            <option value="">Any mode</option><option value="remote">Remote</option><option value="hybrid">Hybrid</option><option value="onsite">On-site</option>
          </select>
          <select aria-label="Minimum pay" value={filters.pay} onChange={(e) => filter({ pay: e.target.value })}>
            <option value="">Any pay</option>{[50, 75, 100, 125, 150, 200].map((k) => <option key={k} value={k * 1000}>{k}k or more</option>)}
          </select>
          <select aria-label="Job type" value={filters.type} onChange={(e) => filter({ type: e.target.value })}>
            <option value="">Any job type</option><option value="full_time">Full time</option><option value="part_time">Part time</option>
            <option value="contract">Contract</option><option value="temporary">Temporary</option><option value="internship">Internship</option>
          </select>
          </div>
        </form>
      )}
      {company && <p className="small">Only jobs at <strong>{params.get("company")}</strong>. <Link href="/">Show all jobs</Link></p>}

      {shown.length === 0 && (feed.data.titles.length > 0 || searching) && (
        <Card>
          {filtered && (all.length > 0 || hidden) ? (
            <Empty title="No jobs match these filters"><button className="link" onClick={() => filter(NO_FILTERS)}>Clear filters</button></Empty>
          ) : !searching && (
            <Empty title="No open jobs yet">Press Find new jobs, or <Link href="/preferences">add more job titles and companies</Link>.</Empty>
          )}
          {searching && all.length === 0 && <Loading label="Looking for jobs…" />}
        </Card>
      )}
      {shown.length > 0 && (
        <div className="feed-cols">
          <div className="feed-list">
            <div className="row between small muted">
              <span>{shown.length} job{shown.length === 1 ? "" : "s"}{feed.data.more > 0 && !filtered ? ` (the first of ${shown.length + feed.data.more})` : ""}</span>
              {filtered && <button className="link" onClick={() => filter(NO_FILTERS)}>Clear filters</button>}
            </div>
            {["all", "fits"].includes(filters.show) && <h2 className="feed-group">Inside your rules ({fits.length})</h2>}
            {fits.length === 0 && filters.show === "all" && rest.length > 0 && (
              <p className="small muted">None right now. New ones show up here as they are posted. You can still apply to the jobs below yourself.</p>
            )}
            {fits.map(card)}
            {rest.length > 0 && filters.show === "all" && <h2 className="feed-group">More jobs that match your titles ({rest.length})</h2>}
            {rest.map(card)}
          </div>
          <div className="feed-detail">
            {current && (
              <JobPanel key={current.job_id} job={current} sendsUnseen={d?.sends_unseen ?? false} busy={busy || !d} hidden={hidden}
                onApply={(first) => void start([current.job_id], first)} onChanged={reloadFeed}
                onLike={() => void setState(current, current.liked ? "new" : "shortlisted")}
                onDismiss={() => void setState(current, hidden ? "new" : "dismissed")} />
            )}
          </div>
        </div>
      )}

      {chosen.length > 0 && !hidden && (
        <div className="easy-bar">
          <button className="btn btn-ghost" onClick={() => setPicked(new Set())}>Clear</button>
          {d?.sends_unseen && <button className="btn" disabled={busy} onClick={() => void start(chosen, true)}>Let me check first</button>}
          <button className="btn btn-primary btn-big" disabled={busy} onClick={() => void start(chosen)}>
            {busy ? "Starting…" : `Apply to ${chosen.length} job${chosen.length === 1 ? "" : "s"}`}</button>
        </div>
      )}
    </div>
  );
}

function JobCard({ j, current, picked, onPick, onOpen }: {
  j: FeedJob; current: boolean; picked: boolean; onPick?: () => void; onOpen: (e: React.MouseEvent) => void;
}) {
  return (
    <article className={`feed-card ${current ? "feed-current" : ""} ${picked ? "easy-picked" : ""}`}>
      {j.one_tap && onPick ? <input type="checkbox" className="easy-check" aria-label={`Select ${j.title} at ${j.company}`} checked={picked} onChange={onPick} />
        : <span className="easy-check" aria-hidden />}
      <Link href={`/jobs/${j.job_id}`} className="feed-link" onClick={onOpen} aria-current={current || undefined}>
        <span className="job-title">{j.title}</span>
        <span className="small">{j.company} <span className="muted">· {jobFacts(j)}</span></span>
        <span className="small muted">{postedLabel(j)} · {salary(j.salary_min, j.salary_max, j.salary_currency) ?? "Pay not listed"}</span>
        <span className="tags">
          {j.outside.length > 0 && <Badge tone="ok">{j.outside[0]}</Badge>}
          {!j.one_tap && <Badge>Apply on their site</Badge>}
          {j.liked && <Badge tone="low">♥ Liked</Badge>}
          {j.matched.slice(0, 3).map((s) => <span key={s} className="tag tag-have">✓ {s}</span>)}
        </span>
      </Link>
      <ScoreBadge score={j.score} />
    </article>
  );
}

/** The two things needed before the first application, one at a time. */
function Setup({ titles, hasResume, onTitles }: { titles: string[]; hasResume: boolean; onTitles: () => Promise<void> }) {
  const [text, setText] = useState("");
  const action = useAction();
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    const ok = await action.run(async () => {
      await api("/preferences", { method: "PUT", body: { target_titles: toList(text) } });
      await api("/watchlist/seed", { method: "POST" });  // employers to search: a new account has none
      return true;
    });
    if (ok) await onTitles();
  };
  return (
    <Card title="Get started" className="card-highlight">
      <ol className="setup">
        <li className={titles.length ? "setup-done" : ""}>
          <strong>What job are you looking for?</strong>
          {titles.length ? <span className="muted"> {titles.join(", ")}</span> : (
            <form className="row gap-s wrap" onSubmit={(e) => void save(e)}>
              <input className="w-field" aria-label="Job title" placeholder="QA Engineer, SDET" value={text} onChange={(e) => setText(e.target.value)} />
              <button className="btn btn-primary" disabled={action.busy || !text.trim()}>{action.busy ? "Saving…" : "Show me jobs"}</button>
            </form>
          )}
          <ErrorBox error={action.error} />
        </li>
        <li className={hasResume ? "setup-done" : ""}>
          <strong>Add your resume</strong><span className="muted"> so each application is written from your real experience.</span>
          {!hasResume && <div><Link className={titles.length ? "btn btn-primary" : "btn"} href="/profile">Add my resume</Link></div>}
        </li>
      </ol>
    </Card>
  );
}

export default function JobsPage() {
  return <Suspense fallback={<Loading />}><JobsInner /></Suspense>;
}
