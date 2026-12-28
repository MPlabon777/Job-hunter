"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { Card, Empty, ErrorBox, Loading, PageHead } from "@/components/ui";
import { useAction, useApi } from "@/components/useApi";
import { api, download } from "@/lib/api";
import { humanize, whenShort } from "@/lib/format";
import type { Application, Interview } from "@/lib/types";
import { addDays, sameDay, toLocalInput, weekStart } from "@/lib/week";

const KINDS: [string, string][] = [["video", "Video call"], ["phone", "Phone call"], ["onsite", "In person"], ["test", "Test or task"], ["other", "Other"]];
const OPEN = ["applied", "under_review", "interview", "offer"];
const kindName = (k: string) => KINDS.find(([key]) => key === k)?.[1] ?? humanize(k);
const time = (iso: string) => new Date(iso).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
const isLink = (s: string | null) => Boolean(s && /^https?:\/\/\S+$/i.test(s.trim()));

type Draft = { id?: string; application_id: string; when: string; duration_minutes: number; kind: string; place: string; notes: string };

function Interviews() {
  const params = useSearchParams();
  const forApplication = params.get("application");
  const [start, setStart] = useState(() => weekStart(new Date()));
  const end = addDays(start, 7);
  const week = useApi<Interview[]>(`/interviews?start=${encodeURIComponent(start.toISOString())}&end=${encodeURIComponent(end.toISOString())}`);
  const [now] = useState(() => new Date());
  const upcoming = useApi<Interview[]>(`/interviews?start=${encodeURIComponent(now.toISOString())}`);
  const apps = useApi<Application[]>("/applications");
  const action = useAction();
  const [draft, setDraft] = useState<Draft | null>(null);

  const blank = (application_id = ""): Draft => {
    const day = addDays(new Date(), 1);
    day.setHours(10);
    return { application_id, when: toLocalInput(day), duration_minutes: 45, kind: "video", place: "", notes: "" };
  };
  useEffect(() => { if (forApplication) setDraft(blank(forApplication)); }, [forApplication]);

  const reload = () => Promise.all([week.reload(), upcoming.reload(), apps.reload()]);
  const edit = (i: Interview) => {
    setDraft({ id: i.id, application_id: i.application_id, when: toLocalInput(new Date(i.starts_at)), duration_minutes: i.duration_minutes, kind: i.kind, place: i.place ?? "", notes: i.notes ?? "" });
    window.scrollTo({ top: 0, behavior: "smooth" });
  };
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!draft) return;
    const starts = new Date(draft.when);
    const body = { starts_at: starts.toISOString(), duration_minutes: draft.duration_minutes, kind: draft.kind, place: draft.place.trim() || null, notes: draft.notes.trim() || null };
    const saved = await action.run(() => draft.id
      ? api<Interview>(`/interviews/${draft.id}`, { method: "PATCH", body })
      : api<Interview>("/interviews", { body: { ...body, application_id: draft.application_id } }));
    if (!saved) return;
    setDraft(null);
    setStart(weekStart(starts));
    await reload();
  };
  const remove = async (id: string) => {
    if (await action.run(async () => { await api(`/interviews/${id}`, { method: "DELETE" }); return true; })) { setDraft(null); await reload(); }
  };

  const days = Array.from({ length: 7 }, (_, n) => addDays(start, n));
  const open = (apps.data ?? []).filter((a) => OPEN.includes(a.status));
  const range = `${start.toLocaleDateString(undefined, { month: "short", day: "numeric" })} – ${addDays(start, 6).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" })}`;

  return (
    <>
      <PageHead title="Interviews" sub="Your interviews this week, with notes to prepare for each one."
        actions={!draft && <button className="btn btn-primary" onClick={() => setDraft(blank())}>Add interview</button>} />
      <ErrorBox error={action.error ?? week.error ?? upcoming.error} />

      {draft && (
        <Card title={draft.id ? "Change interview" : "Add interview"} className="card-highlight">
          {!draft.id && apps.data && open.length === 0 ? (
            <Empty title="No sent applications yet">Interviews belong to an application. If you applied somewhere yourself, open that job under <Link href="/applications">Applications</Link> and set it to Applied first.</Empty>
          ) : (
            <form className="form-grid" onSubmit={save}>
              {!draft.id && (
                <label className="span-2">Job<select required value={draft.application_id} onChange={(e) => setDraft({ ...draft, application_id: e.target.value })}>
                  <option value="">Choose the job…</option>
                  {open.map((a) => <option key={a.id} value={a.id}>{a.job_title}{a.company ? ` at ${a.company}` : ""}</option>)}
                </select></label>
              )}
              <label>Date and time<input type="datetime-local" required value={draft.when} onChange={(e) => setDraft({ ...draft, when: e.target.value })} /></label>
              <label>Length in minutes<input type="number" required min={5} max={600} step={5} value={draft.duration_minutes} onChange={(e) => setDraft({ ...draft, duration_minutes: Number(e.target.value) })} /></label>
              <label>Kind<select value={draft.kind} onChange={(e) => setDraft({ ...draft, kind: e.target.value })}>{KINDS.map(([k, label]) => <option key={k} value={k}>{label}</option>)}</select></label>
              <label>Link, address or phone number<input maxLength={1000} value={draft.place} onChange={(e) => setDraft({ ...draft, place: e.target.value })} /></label>
              <label className="span-2">Notes<textarea rows={3} maxLength={5000} placeholder="Who you will meet, what to bring" value={draft.notes} onChange={(e) => setDraft({ ...draft, notes: e.target.value })} /></label>
              <div className="row gap-s wrap span-2">
                <button className="btn btn-primary" disabled={action.busy}>Save interview</button>
                <button type="button" className="btn" onClick={() => setDraft(null)}>Cancel</button>
                {draft.id && <button type="button" className="btn btn-ghost" disabled={action.busy} onClick={() => void remove(draft.id!)}>Take off the calendar</button>}
              </div>
            </form>
          )}
        </Card>
      )}

      <Card title={range} actions={<>
        <button className="btn btn-s" aria-label="Previous week" onClick={() => setStart(addDays(start, -7))}>←</button>
        <button className="btn btn-s" onClick={() => setStart(weekStart(new Date()))}>This week</button>
        <button className="btn btn-s" aria-label="Next week" onClick={() => setStart(addDays(start, 7))}>→</button>
      </>}>
        <div className="week">
          {days.map((d) => {
            const items = (week.data ?? []).filter((i) => sameDay(new Date(i.starts_at), d));
            return (
              <section key={d.toISOString()} className={`week-day ${sameDay(d, now) ? "week-today" : ""} ${items.length ? "" : "week-empty"}`}>
                <h3>{d.toLocaleDateString(undefined, { weekday: "short" })} <span>{d.getDate()}</span></h3>
                {items.map((i) => (
                  <button key={i.id} className="week-item" onClick={() => edit(i)}>
                    <strong>{time(i.starts_at)}</strong><span>{i.job_title}</span><span className="muted">{i.company}</span>
                  </button>
                ))}
              </section>
            );
          })}
        </div>
        {week.data?.length === 0 && <p className="small muted">No interviews this week.</p>}
      </Card>

      <Card title="Coming up">
        {!upcoming.data ? <Loading /> : !upcoming.data.length ? <Empty title="Nothing booked">When an employer invites you, add the interview here. You get a reminder the day before.</Empty> : (
          <ul className="easy-items">
            {upcoming.data.map((i) => (
              <li key={i.id}>
                <div className="grow">
                  <strong>{whenShort(i.starts_at)}</strong> <span className="muted small">{i.duration_minutes} min · {kindName(i.kind)}</span>
                  <div><Link className="job-title" href={`/applications/${i.application_id}`}>{i.job_title}</Link> <span className="muted">{i.company}</span></div>
                  {i.place && <div className="small">{isLink(i.place) ? <a href={i.place.trim()} target="_blank" rel="noopener noreferrer">Join the call ↗</a> : i.place}</div>}
                  {i.notes && <div className="small muted prewrap">{i.notes}</div>}
                </div>
                <div className="row gap-s wrap">
                  <Link className="btn btn-primary btn-s" href={`/jobs/${i.job_id}/prep`}>Prepare</Link>
                  <button className="btn btn-s" onClick={() => void action.run(() => download(`/interviews/${i.id}/calendar.ics`, "interview.ics"))}>Add to my calendar</button>
                  <button className="btn btn-s btn-ghost" onClick={() => edit(i)}>Change</button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </>
  );
}

export default function InterviewsPage() {
  return <Suspense fallback={<Loading />}><Interviews /></Suspense>;
}
