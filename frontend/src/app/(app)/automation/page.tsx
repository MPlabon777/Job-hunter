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
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    if (!state.data) return;
    setMode(state.data.automation_mode);
    setDaily(state.data.daily_application_limit);
    setTotal(state.data.total_application_limit?.toString() ?? "");
  }, [state.data]);

  useEffect(() => {
    const h = () => void state.reload();
    window.addEventListener("automation-changed", h);
    return () => window.removeEventListener("automation-changed", h);
  }, [state]);

  if (state.error) return <ErrorBox error={state.error} />;
  if (!state.data) return <Loading />;
  const s = state.data;
  const needsPassword = mode === "autonomous" && s.automation_mode !== "autonomous";

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    const body: Record<string, unknown> = { automation_mode: mode, daily_application_limit: daily,
      total_application_limit: total === "" ? null : Number(total) };
    if (mode === "autonomous") body.current_password = password;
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
          <Notice tone="warn">Submission to real employer sites is switched off on this server. Until it is enabled, agents can fill and submit forms only on the bundled test site.</Notice>
          <div className="form-grid">
            <label>Daily application limit<input type="number" min={0} max={100} value={daily} onChange={(e) => setDaily(Number(e.target.value))} /></label>
            <label>Total application limit (blank for none)<input type="number" min={0} max={10000} value={total} onChange={(e) => setTotal(e.target.value)} /></label>
            {needsPassword && <label>Confirm with your password<input type="password" required autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} /></label>}
          </div>
          <ErrorBox error={action.error} />
          <div className="row gap-s"><button className="btn btn-primary" disabled={action.busy}>Save</button>{saved && <span className="muted small">Saved</span>}</div>
        </Card>
      </form>
    </>
  );
}
