"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { Badge, Card, Empty, ErrorBox, Loading, Notice, PageHead } from "@/components/ui";
import { useAction, useApi } from "@/components/useApi";
import { api } from "@/lib/api";
import type { JobDetail, PracticeFeedback, Prep, PrepQuestion } from "@/lib/types";

const GROUPS: [PrepQuestion["group"], string, string][] = [
  ["about you", "About you", ""],
  ["this job", "About this job", ""],
  ["skills", "Skills you have", "Each comes with your own examples from your resume."],
  ["gaps", "Skills your profile does not show", "Expect these, and answer them straight."],
];

export default function PrepPage() {
  const { id } = useParams<{ id: string }>();
  const job = useApi<JobDetail>(`/jobs/${id}`);
  const prep = useApi<Prep>(`/jobs/${id}/interview-prep`, { allow404: true });
  const action = useAction();
  const make = async () => {
    const r = await action.run(() => api<Prep>(`/jobs/${id}/interview-prep`, { body: {} }));
    if (r) prep.setData(r);
  };
  const p = prep.data;
  if (job.error) return <ErrorBox error={job.error} />;
  if (!job.data || (prep.loading && !p)) return <Loading />;
  return (
    <div className="easy">
      <PageHead title="Interview preparation" sub={<><Link href={`/jobs/${id}`}>{job.data.title}</Link>{job.data.company ? ` at ${job.data.company}` : ""}</>}
        actions={p && <button className="btn" disabled={action.busy} onClick={() => void make()}>{action.busy ? "Working…" : "Start over"}</button>} />
      <ErrorBox error={action.error ?? prep.error} />
      {!p ? (
        <Card><Empty title="Get ready for this interview">
          <p>You get the questions this employer is likely to ask, your own examples to answer them, and a place to practice.</p>
          <button className="btn btn-primary" disabled={action.busy} onClick={() => void make()}>{action.busy ? "Reading the posting…" : "Prepare me"}</button>
        </Empty></Card>
      ) : (
        <>
          {!p.model && <Notice>These come from the posting and your resume without AI. With an AI key set up, you also get questions written for this job.</Notice>}
          {GROUPS.map(([group, title, sub]) => {
            const items = p.questions.filter((q) => q.group === group);
            return items.length > 0 && (
              <Card key={group} title={title}>
                {sub && <p className="small muted">{sub}</p>}
                {items.map((q) => <Question key={q.question} jobId={id} q={q} />)}
              </Card>
            );
          })}
          <Card title="Questions to ask them">
            <ul>{p.ask_them.map((q) => <li key={q}>{q}</li>)}</ul>
          </Card>
        </>
      )}
    </div>
  );
}

function Question({ jobId, q }: { jobId: string; q: PrepQuestion }) {
  const action = useAction();
  const [answer, setAnswer] = useState("");
  const [feedback, setFeedback] = useState<PracticeFeedback | null>(null);
  const check = async () => {
    const r = await action.run(() => api<PracticeFeedback>(`/jobs/${jobId}/interview-prep/practice`, { body: { question: q.question, answer } }));
    if (r) setFeedback(r);
  };
  return (
    <details className="prep-q">
      <summary>{q.question}</summary>
      <div className="stack">
        <p className="small muted">{q.why}</p>
        {q.talking_point && <p><Badge tone="info">Suggested</Badge> {q.talking_point}</p>}
        {q.evidence.length > 0 && <div><strong className="small">From your resume</strong><ul className="small">{q.evidence.map((e) => <li key={e.fact_id}>{e.text}</li>)}</ul></div>}
        {q.tip && <p className="small">{q.tip}</p>}
        <label>Practice your answer<textarea rows={4} maxLength={6000} value={answer} placeholder="Type it, or use your phone's microphone key and say it out loud" onChange={(e) => setAnswer(e.target.value)} /></label>
        <div><button className="btn btn-s" disabled={!answer.trim() || action.busy} onClick={() => void check()}>{action.busy ? "Reading…" : "Get feedback"}</button></div>
        <ErrorBox error={action.error} />
        {feedback && (
          <div className="small" aria-live="polite">
            {feedback.good.length > 0 && <><strong>Good</strong><ul>{feedback.good.map((x) => <li key={x}>{x}</li>)}</ul></>}
            {feedback.improve.length > 0 && <><strong>Better next time</strong><ul>{feedback.improve.map((x) => <li key={x}>{x}</li>)}</ul></>}
            <span className="muted">Your answer is not saved.</span>
          </div>
        )}
      </div>
    </details>
  );
}
