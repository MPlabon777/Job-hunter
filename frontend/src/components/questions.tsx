"use client";

import Link from "next/link";
import { useState } from "react";
import { Badge, ErrorBox, Notice } from "@/components/ui";
import { useAction } from "@/components/useApi";
import { api } from "@/lib/api";
import type { InboxQuestion } from "@/lib/types";

/** One question that stopped an application. Saving answers it for every future form too. */
export function InboxItem({ q, onSaved }: { q: InboxQuestion; onSaved: () => Promise<void> }) {
  const action = useAction();
  const [value, setValue] = useState("");
  const [done, setDone] = useState<string | null>(null);
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    const r = await action.run(() => api<{ saved_as: string; resumed: string[] }>(
      "/profile/questions/answer", { method: "POST", body: { question_id: q.id, answer: value } }));
    if (r) {
      setDone(r.resumed.length ? `Saved. ${r.resumed.length} application${r.resumed.length === 1 ? " is" : "s are"} continuing.` : "Saved.");
      await onSaved();
    }
  };
  const apps = q.applications.map((a) => (
    <Link key={a.id} href={`/applications/${a.id}`}>{a.job_title}{a.company ? ` at ${a.company}` : ""}</Link>
  ));
  return (
    <form onSubmit={save} className="fact stack" style={{ alignItems: "stretch", paddingBottom: ".9rem" }}>
      <div><strong>{q.question}</strong> {q.sensitive && <Badge>sensitive</Badge>}</div>
      {q.prompt && <div className="small muted">Part of your answer profile: {q.prompt}</div>}
      <div className="small muted">Waiting: {apps.reduce<React.ReactNode[]>((acc, el, i) => (i ? [...acc, ", ", el] : [el]), [])}</div>
      {q.always_ask ? (
        <Notice tone="warn">Job-Hunter never answers this one for you. Open the application and finish it on the employer&apos;s site, or skip it.</Notice>
      ) : (
        <>
          {q.options.length ? (
            <div className="row gap-s wrap">
              {q.options.map((o) => (
                <label key={o} className="check"><input type="radio" name={q.id} checked={value === o} onChange={() => setValue(o)} /> {o}</label>
              ))}
            </div>
          ) : q.kind === "textarea" ? (
            <textarea rows={3} value={value} onChange={(e) => setValue(e.target.value)} placeholder="Your answer, in your own words" />
          ) : (
            <input value={value} onChange={(e) => setValue(e.target.value)} placeholder="Your answer" />
          )}
          <ErrorBox error={action.error} />
          <div className="row gap-s">
            <button className="btn btn-primary btn-s" disabled={action.busy || !value.trim()}>Save for every application</button>
            {done && <span className="small muted">{done}</span>}
          </div>
        </>
      )}
    </form>
  );
}
