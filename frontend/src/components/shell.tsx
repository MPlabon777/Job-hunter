"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { useAuth } from "@/components/auth";
import { useApi } from "@/components/useApi";
import { api } from "@/lib/api";
import { humanize } from "@/lib/format";
import type { AutomationState } from "@/lib/types";

const NAV = [
  { href: "/", label: "Overview" },
  { href: "/apply", label: "Easy apply" },
  { href: "/jobs", label: "Jobs" },
  { href: "/applications", label: "Applications" },
  { href: "/interviews", label: "Interviews" },
  { href: "/companies", label: "Companies" },
  { href: "/salaries", label: "Pay & calculators" },
  { href: "/activity", label: "Agent activity" },
  { href: "/notifications", label: "Notifications" },
  { href: "/reports", label: "Reports" },
  { href: "/profile", label: "Profile & resume" },
  { href: "/answers", label: "Application answers" },
  { href: "/preferences", label: "Job preferences" },
  { href: "/automation", label: "Automation" },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const { user, ready, logout } = useAuth();
  const router = useRouter();
  const path = usePathname();
  const [open, setOpen] = useState(false);
  const automation = useApi<AutomationState>(user ? "/automation" : null);
  const [toggling, setToggling] = useState(false);
  const [toggleError, setToggleError] = useState<string | null>(null);
  const unread = useApi<{ id: string }[]>(user ? "/notifications?unread_only=true" : null);
  const questions = useApi<{ id: string }[]>(user ? "/profile/questions" : null);

  useEffect(() => { if (ready && !user) router.replace("/login"); }, [ready, user, router]);
  useEffect(() => { setOpen(false); }, [path]);
  useEffect(() => {
    const h = () => { void automation.reload(); void unread.reload(); void questions.reload(); };
    window.addEventListener("automation-changed", h);
    return () => window.removeEventListener("automation-changed", h);
  }, [automation, unread, questions]);

  if (!ready || !user) return <div className="center muted">Loading…</div>;

  const state = automation.data;
  const toggle = async () => {
    if (!state || toggling) return;
    setToggling(true);
    setToggleError(null);
    try {
      const next = await api<AutomationState>(
        state.automation_paused ? "/automation/resume" : "/automation/pause", { method: "POST" });
      automation.setData(next);
      window.dispatchEvent(new Event("automation-changed"));
    } catch (e) {
      // The emergency stop must never fail silently.
      setToggleError(e instanceof Error ? e.message : "The request failed");
    } finally {
      setToggling(false);
    }
  };
  const isActive = (href: string) => (href === "/" ? path === "/" : path.startsWith(href));

  return (
    <div className="shell">
      <aside className={`sidebar ${open ? "open" : ""}`}>
        <div className="brand">Job-Hunter</div>
        <nav>
          {NAV.map((n) => (
            <Link key={n.href} href={n.href} className={isActive(n.href) ? "active" : ""}>
              {n.label}
              {n.href === "/notifications" && unread.data && unread.data.length > 0 && (
                <span className="count">{unread.data.length}</span>
              )}
              {n.href === "/answers" && questions.data && questions.data.length > 0 && (
                <span className="count">{questions.data.length}</span>
              )}
            </Link>
          ))}
        </nav>
        <div className="sidebar-foot">
          <div className="muted small">{user.email}</div>
          <button className="link" onClick={() => void logout()}>Sign out</button>
        </div>
      </aside>
      <div className="main">
        <header className="topbar">
          <button className="menu" aria-label="Menu" onClick={() => setOpen(!open)}>☰</button>
          {state && (
            <div className="row gap-s">
              <span className={`dot ${state.automation_paused ? "dot-paused" : "dot-on"}`} />
              <span className="small">
                {humanize(state.automation_mode)} · {state.automation_paused ? "paused" : "running"}
              </span>
              <button className={state.automation_paused ? "btn btn-s" : "btn btn-s btn-danger"}
                disabled={toggling} onClick={() => void toggle()}>
                {toggling ? "Working…" : state.automation_paused ? "Resume automation" : "Pause all automation"}
              </button>
              {toggleError && <span className="small error" role="alert">
                Could not {state.automation_paused ? "resume" : "pause"}: {toggleError}. Try again.</span>}
            </div>
          )}
        </header>
        <main className="content">{children}</main>
      </div>
    </div>
  );
}
