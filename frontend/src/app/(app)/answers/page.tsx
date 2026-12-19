"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { Badge, Card, Empty, ErrorBox, Loading, Notice, PageHead } from "@/components/ui";
import { useAction, useApi } from "@/components/useApi";
import { api } from "@/lib/api";
import type { AnswerProfile, InboxQuestion, ProfileQuestion } from "@/lib/types";

export default function AnswersPage() {
  const profile = useApi<AnswerProfile>("/profile/answer-profile");
  const inbox = useApi<InboxQuestion[]>("/profile/questions");
  const reload = async () => { await Promise.all([profile.reload(), inbox.reload()]); };
  return (
    <>
      <PageHead title="Application answers"
        sub="Answer the usual application questions once. Every application, by the agents or the extension, uses these answers, so you are not asked again." />
      <InboxSection inbox={inbox} onSaved={reload} />
      {profile.loading && !profile.data ? <Loading /> : profile.data &&
        <ProfileForm data={profile.data} onSaved={reload} />}
      <ErrorBox error={profile.error ?? inbox.error} />
      {profile.data && profile.data.custom.length > 0 && <CustomAnswers data={profile.data} onChanged={reload} />}
    </>
  );
}

// ---- new questions from applications ---------------------------------------------------------

function InboxSection({ inbox, onSaved }: {
  inbox: ReturnType<typeof useApi<InboxQuestion[]>>; onSaved: () => Promise<void>;
}) {
  if (inbox.loading && !inbox.data) return null;
  const items = inbox.data ?? [];
  return (
    <Card title={items.length ? `New questions (${items.length})` : "New questions"} className={items.length ? "card-highlight" : ""}>
      {items.length === 0 ? (
        <p className="small muted">No application is waiting on a question. When a form asks something new, it shows up here once, and the application waits while the others carry on.</p>
      ) : (
        <div className="stack">
          <p className="small muted">Each answer is saved for good and used on every form that asks the same thing, at any company. Applications waiting on it continue as soon as you save.</p>
          {items.map((q) => <InboxItem key={q.id} q={q} onSaved={onSaved} />)}
        </div>
      )}
    </Card>
  );
}

function InboxItem({ q, onSaved }: { q: InboxQuestion; onSaved: () => Promise<void> }) {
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

// ---- the answer profile ----------------------------------------------------------------------

function initial(data: AnswerProfile): Record<string, string> {
  return Object.fromEntries(data.questions.map((q) => [q.key, q.answer ?? q.suggestion ?? ""]));
}

function ProfileForm({ data, onSaved }: { data: AnswerProfile; onSaved: () => Promise<void> }) {
  const action = useAction();
  const [values, setValues] = useState<Record<string, string>>(() => initial(data));
  const [note, setNote] = useState<string | null>(null);
  useEffect(() => { setValues(initial(data)); }, [data]);

  const groups = useMemo(() => {
    const out: { label: string; questions: ProfileQuestion[] }[] = [];
    for (const q of data.questions) {
      const last = out[out.length - 1];
      if (last && last.label === q.group_label) last.questions.push(q);
      else out.push({ label: q.group_label, questions: [q] });
    }
    return out;
  }, [data]);
  const unsaved = data.questions.filter((q) => (values[q.key] ?? "") !== (q.answer ?? "")).length;
  const filled = data.questions.filter((q) => (values[q.key] ?? "").trim()).length;

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    const answers: Record<string, string> = {};
    for (const q of data.questions) {
      const v = (values[q.key] ?? "").trim();
      if (v !== (q.answer ?? "")) answers[q.key] = v;  // "" removes a saved answer
    }
    const r = await action.run(() => api<{ saved: number; resumed: string[] }>(
      "/profile/answer-profile", { method: "PUT", body: { answers } }));
    if (r) {
      setNote(r.resumed.length ? `Saved. ${r.resumed.length} waiting application${r.resumed.length === 1 ? " is" : "s are"} continuing.` : "Saved.");
      setTimeout(() => setNote(null), 4000);
      await onSaved();
    }
  };

  return (
    <form onSubmit={save} className="stack">
      <Card title="Your answer profile" actions={<span className="small muted">{data.answered} of {data.total} saved</span>}>
        <p className="small muted">
          Pre-filled answers marked <Badge tone="info">suggested</Badge> come from your resume or are the usual answer. Nothing is used until you save.
          Leave a question blank to be asked when a form needs it. Self-identification questions are never pre-filled; forms get your answer, or their own &ldquo;decline&rdquo; option when you leave one blank.
        </p>
      </Card>
      {groups.map((g) => (
        <Card key={g.label} title={g.label}>
          <div className="form-grid">
            {g.questions.map((q) => (
              <QuestionInput key={q.key} q={q} value={values[q.key] ?? ""}
                onChange={(v) => setValues((cur) => ({ ...cur, [q.key]: v }))} />
            ))}
          </div>
        </Card>
      ))}
      <div className="card row gap-s wrap" style={{ position: "sticky", bottom: 0, zIndex: 2, flexDirection: "row", alignItems: "center" }}>
        <button className="btn btn-primary" disabled={action.busy || unsaved === 0}>
          {action.busy ? "Saving…" : unsaved ? `Save ${unsaved} answer${unsaved === 1 ? "" : "s"}` : "All saved"}
        </button>
        <span className="small muted">{filled} of {data.total} answered</span>
        {note && <span className="small">{note}</span>}
        <ErrorBox error={action.error} />
      </div>
    </form>
  );
}

function QuestionInput({ q, value, onChange }: { q: ProfileQuestion; value: string; onChange: (v: string) => void }) {
  const suggested = !q.answer && q.suggestion && value === q.suggestion;
  const label = (
    <span>{q.prompt} {suggested && <Badge tone="info">suggested</Badge>} {!q.answer && !value && <Badge tone="low">not answered</Badge>}</span>
  );
  let input: React.ReactNode;
  if (q.input === "yes_no" || q.input === "choice") {
    const choices = q.input === "yes_no" ? ["Yes", "No"] : q.choices;
    const custom = value && !choices.includes(value);
    input = (
      <select value={custom ? "__custom" : value} onChange={(e) => onChange(e.target.value === "__custom" ? value : e.target.value)}>
        <option value="">Ask me when a form needs it</option>
        {choices.map((c) => <option key={c} value={c}>{c}</option>)}
        {custom && <option value="__custom">{value}</option>}
      </select>
    );
  } else {
    input = <input type={q.input === "number" ? "number" : "text"} min={0} value={value} onChange={(e) => onChange(e.target.value)} />;
  }
  return (
    <label>
      {label}
      {input}
      {q.help && <span className="small muted">{q.help}</span>}
    </label>
  );
}

// ---- answers to other questions --------------------------------------------------------------

function CustomAnswers({ data, onChanged }: { data: AnswerProfile; onChanged: () => Promise<void> }) {
  const action = useAction();
  const remove = async (key: string) => {
    await action.run(() => api(`/profile/answers/${key}`, { method: "DELETE" }));
    await onChanged();
  };
  return (
    <Card title={`Other saved answers (${data.custom.length})`}>
      <p className="small muted">Answers you gave to questions outside the profile. Each is reused wherever a form asks the same question.</p>
      <ErrorBox error={action.error} />
      {data.custom.length === 0 ? <Empty title="None yet" /> : (
        <table className="table"><tbody>
          {data.custom.map((a) => (
            <tr key={a.key}>
              <td><strong>{a.question}</strong></td>
              <td>{a.sensitive ? "••••" : a.answer}</td>
              <td className="nowrap"><button className="btn btn-s btn-ghost" disabled={action.busy} onClick={() => void remove(a.key)}>Delete</button></td>
            </tr>
          ))}
        </tbody></table>
      )}
    </Card>
  );
}
