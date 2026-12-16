"use client";

import { useEffect, useState } from "react";
import { Card, ErrorBox, Loading, Notice, PageHead } from "@/components/ui";
import { useAction, useApi } from "@/components/useApi";
import { api } from "@/lib/api";
import type { AutomationMode, AutomationState } from "@/lib/types";

const MODES: { value: AutomationMode; title: string; text: string }[] = [
  { value: "research_only", title: "Research only",
    text: "Agents search, score, analyze and draft materials. Nothing is ever submitted." },
  { value: "assisted", title: "Assisted application",
    text: "Agents prepare and fill applications, then wait for you to approve each one before it is submitted." },
  { value: "autonomous", title: "Authorized autonomous application",
    text: "Agents may submit applications that pass your rules, within your daily and total limits. Needs your password to turn on." },
];

export default function AutomationPage() {
  const state = useApi<AutomationState>("/automation");
  const action = useAction();
  const [mode, setMode] = useState<AutomationMode>("research_only");
  const [daily, setDaily] = useState(5);
  const [total, setTotal] = useState<string>("");
  const [password, setPassword] = useState("");
  const [autoPrepare, setAutoPrepare] = useState(false);
  const [autoApprove, setAutoApprove] = useState(false);
  const [perRun, setPerRun] = useState(3);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    if (!state.data) return;
    setMode(state.data.automation_mode);
    setDaily(state.data.daily_application_limit);
    setTotal(state.data.total_application_limit?.toString() ?? "");
    setAutoPrepare(state.data.auto_prepare_applications);
    setAutoApprove(state.data.auto_approve_documents);
    setPerRun(state.data.max_auto_prepare_per_run);
  }, [state.data]);

  useEffect(() => {
    const h = () => void state.reload();
    window.addEventListener("automation-changed", h);
    return () => window.removeEventListener("automation-changed", h);
  }, [state]);

  if (state.error) return <ErrorBox error={state.error} />;
  if (!state.data) return <Loading />;
  const s = state.data;
  const approveOn = mode === "autonomous" && autoApprove;
  const needsPassword = (mode === "autonomous" && s.automation_mode !== "autonomous")
    || (approveOn && !s.auto_approve_documents);

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    const body: Record<string, unknown> = { automation_mode: mode, daily_application_limit: daily,
      total_application_limit: total === "" ? null : Number(total),
      auto_prepare_applications: mode !== "research_only" && autoPrepare,
      auto_approve_documents: approveOn, max_auto_prepare_per_run: perRun };
    if (needsPassword) body.current_password = password;
    const r = await action.run(() => api<AutomationState>("/automation", { method: "PUT", body }));
    if (r) { state.setData(r); window.dispatchEvent(new Event("automation-changed")); setPassword(""); setSaved(true); setTimeout(() => setSaved(false), 2500); }
  };
  const togglePause = async () => {
    const r = await action.run(() => api<AutomationState>(s.automation_paused ? "/automation/resume" : "/automation/pause", { method: "POST" }));
    if (r) { state.setData(r); window.dispatchEvent(new Event("automation-changed")); }
  };

  return (
    <>
      <PageHead title="Automation" sub="What agents may do on their own. Every change is recorded in your audit log." />
      <Card title="Emergency stop" className={s.automation_paused ? "card-highlight" : ""}>
        <p>{s.automation_paused ? "All automation is paused. Scheduled searches and agent workflows will not run." :
          "Automation is running. Pausing stops scheduled searches and halts every workflow at its next step."}</p>
        <button className={s.automation_paused ? "btn btn-primary" : "btn btn-danger"} disabled={action.busy} onClick={() => void togglePause()}>
          {s.automation_paused ? "Resume automation" : "Pause all automation now"}</button>
      </Card>
      <form onSubmit={save}>
        <Card title="Mode">
          <div className="modes">
            {MODES.map((m) => (
              <label key={m.value} className={`mode ${mode === m.value ? "mode-on" : ""}`}>
                <input type="radio" name="mode" value={m.value} checked={mode === m.value} onChange={() => setMode(m.value)} />
                <strong>{m.title}</strong>
                <span className="small muted">{m.text}</span>
              </label>
            ))}
          </div>
          {s.live_submission_enabled
            ? <Notice tone="info">Submission to real employer sites is switched on for this server. Agents submit only within your mode and limits.</Notice>
            : <Notice tone="warn">Submission to real employer sites is switched off on this server (LIVE_SUBMISSION_ENABLED). Until it is enabled, agents can fill and submit forms only on the bundled test site.</Notice>}
          <p className="small muted">Today: {s.used_today} of {s.daily_application_limit} applications used (days reset at 00:00 UTC).</p>
          <div className="form-grid">
            <label>Daily application limit<input type="number" min={0} max={100} value={daily} onChange={(e) => setDaily(Number(e.target.value))} /></label>
            <label>Total application limit (blank for none)<input type="number" min={0} max={10000} value={total} onChange={(e) => setTotal(e.target.value)} /></label>
          </div>
          <h3 className="h3">Scheduled runs</h3>
          <div className="form-grid">
            <label className="check-block">
              <input type="checkbox" checked={mode !== "research_only" && autoPrepare} disabled={mode === "research_only"}
                onChange={(e) => setAutoPrepare(e.target.checked)} />
              Prepare applications for new top matches automatically
              <span className="small muted">After each scheduled search, tailor a resume and cover letter for the best recent jobs at or above your minimum score, topping the day up to your daily limit. Jobs you already applied to, reposts of them and the same role at the same company are never picked again. Off in research-only mode.</span>
            </label>
            <label>Most applications to prepare per run<input type="number" min={0} max={20} value={perRun} disabled={mode === "research_only" || !autoPrepare} onChange={(e) => setPerRun(Number(e.target.value))} /></label>
            <label className="check-block">
              <input type="checkbox" checked={approveOn} disabled={mode !== "autonomous"}
                onChange={(e) => setAutoApprove(e.target.checked)} />
              Approve generated documents without asking (autonomous mode only)
              <span className="small muted">Documents only ever use your verified facts. With this off, every resume and cover letter waits for your approval. Needs your password to turn on.</span>
            </label>
            {needsPassword && <label>Confirm with your password<input type="password" required autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} /></label>}
          </div>
          <ErrorBox error={action.error} />
          <div className="row gap-s"><button className="btn btn-primary" disabled={action.busy}>Save</button>{saved && <span className="muted small">Saved</span>}</div>
        </Card>
      </form>
    </>
  );
}
