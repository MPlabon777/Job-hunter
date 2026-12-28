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
  { href: "/", label: "Jobs" },
  { href: "/applications", label: "Applications" },
  { href: "/interviews", label: "Interviews" },
  { href: "/profile", label: "Profile & resume", short: "Profile" },
  { href: "/preferences", label: "Job preferences" },
];

/** Needed now and then, so they sit behind one item. */
const MORE = [
  { href: "/answers", label: "Application answers" },
  { href: "/automation", label: "Automation" },
  { href: "/notifications", label: "Notifications" },
  { href: "/companies", label: "Companies" },
  { href: "/salaries", label: "Pay & calculators" },
  { href: "/activity", label: "Agent activity" },
  { href: "/reports", label: "Reports" },
];
const MODES: Record<string, string> = {
  research_only: "Applying is off", assisted: "You check each application", autonomous: "Applies on its own",
};
const TABS = NAV.slice(0, 4);  // the bottom bar on a phone

export function AppShell({ children }: { children: React.ReactNode }) {
  const { user, ready, logout } = useAuth();
  const router = useRouter();
  const path = usePathname();
  const [open, setOpen] = useState(false);
  const [more, setMore] = useState(false);
  const automation = useApi<AutomationState>(user ? "/automation" : null);
  const [toggling, setToggling] = useState(false);
  const [toggleError, setToggleError] = useState<string | null>(null);
  const unread = useApi<{ id: string }[]>(user ? "/notifications?unread_only=true" : null);
  const questions = useApi<{ id: string }[]>(user ? "/profile/questions" : null);
  const waiting = useApi<{ id: string }[]>(user ? "/applications?needs_you=true" : null);

  useEffect(() => { if (ready && !user) router.replace("/login"); }, [ready, user, router]);
  useEffect(() => { setOpen(false); }, [path]);
  useEffect(() => {
    const h = () => { void automation.reload(); void unread.reload(); void questions.reload(); void waiting.reload(); };
    window.addEventListener("automation-changed", h);
    return () => window.removeEventListener("automation-changed", h);
  }, [automation, unread, questions, waiting]);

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
  const isActive = (href: string) => (href === "/" ? path === "/" || path.startsWith("/jobs")
    : path.startsWith(href) || (href === "/applications" && path.startsWith("/apply/")));
  const counts: Record<string, number> = {
    "/applications": waiting.data?.length ?? 0, "/notifications": unread.data?.length ?? 0,
    "/answers": questions.data?.length ?? 0,
  };
  const link = (n: { href: string; label: string; short?: string }, short = false) => (
    <Link key={n.href} href={n.href} className={isActive(n.href) ? "active" : ""} aria-current={isActive(n.href) ? "page" : undefined}>
      {short ? n.short ?? n.label : n.label}{counts[n.href] > 0 && <span className="count">{counts[n.href]}</span>}
    </Link>
  );

  const showMore = more || MORE.some((n) => isActive(n.href));

  return (
    <div className="shell">
      <aside className={`sidebar ${open ? "open" : ""}`}>
        <div className="brand">Job-Hunter</div>
        <nav>
          {NAV.map((n) => link(n))}
          <button className="nav-more" aria-expanded={showMore} onClick={() => setMore(!more)}>More {showMore ? "▴" : "▾"}</button>
          {showMore && MORE.map((n) => link(n))}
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
                {state.automation_paused ? "Everything is paused" : MODES[state.automation_mode] ?? humanize(state.automation_mode)}
              </span>
              <button className={state.automation_paused ? "btn btn-s" : "btn btn-s btn-stop"}
                disabled={toggling} onClick={() => void toggle()}>
                {toggling ? "Working…" : state.automation_paused ? "Resume automation" : "Pause all automation"}
              </button>
              {toggleError && <span className="small error" role="alert">
                Could not {state.automation_paused ? "resume" : "pause"}: {toggleError}. Try again.</span>}
            </div>
          )}
        </header>
        <main className="content">{children}</main>
        <nav className="tabbar" aria-label="Main">{TABS.map((n) => link(n, true))}</nav>
      </div>
    </div>
  );
}
