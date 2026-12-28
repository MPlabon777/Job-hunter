export function timeAgo(iso: string | null | undefined, now: Date = new Date()): string {
  if (!iso) return "unknown";
  const secs = Math.max(0, Math.round((now.getTime() - new Date(iso).getTime()) / 1000));
  if (secs < 60) return "just now";
  const mins = Math.round(secs / 60);
  if (mins < 60) return `${mins} min ago`;
  const hours = Math.round(mins / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.round(hours / 24);
  if (days < 30) return `${days} d ago`;
  return new Date(iso).toLocaleDateString();
}

export function dateTime(iso: string | null | undefined): string {
  return iso ? new Date(iso).toLocaleString() : "";
}

/** "Tue, Jan 5, 3:00 PM" in the reader's time zone. */
export function whenShort(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

export function salary(min: string | null, max: string | null, currency: string | null): string | null {
  if (!min && !max) return null;
  const fmt = (v: string) => Math.round(Number(v) / 1000) + "k";
  const cur = currency ?? "";
  if (min && max) return `${cur} ${fmt(min)}–${fmt(max)}`.trim();
  return `${cur} ${min ? "from " + fmt(min) : "up to " + fmt(max!)}`.trim();
}

export function humanize(value: string | null | undefined): string {
  if (!value) return "";
  const s = value.replace(/_/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export function scoreTone(score: number | null | undefined): "good" | "ok" | "low" | "none" {
  if (score === null || score === undefined) return "none";
  if (score >= 75) return "good";
  if (score >= 55) return "ok";
  return "low";
}

export const STATUS_TONE: Record<string, "good" | "ok" | "low" | "info" | "none"> = {
  applied: "good", under_review: "info", interview: "good", offer: "good",
  ready_to_submit: "info", pending_approval: "ok", materials_prepared: "info",
  submission_uncertain: "low", failed: "low", rejected: "low", withdrawn: "none",
  closed: "none", draft: "ok", approved: "good", succeeded: "good", running: "info",
  waiting_for_user: "ok", cancelled: "none", queued: "none", pending: "ok", superseded: "none",
};

/** Split comma or newline separated input into a clean list. */
export function toList(text: string): string[] {
  return text.split(/[,\n]/).map((s) => s.trim()).filter(Boolean);
}

export function factText(kind: string, p: Record<string, unknown>): string {
  const s = (k: string) => (typeof p[k] === "string" ? (p[k] as string) : "");
  const list = (k: string) => (Array.isArray(p[k]) ? (p[k] as string[]).join(", ") : "");
  switch (kind) {
    case "job": return `${s("title")} at ${s("company")} (${s("start") || "?"} – ${s("end") || "present"})`;
    case "bullet": case "summary": return s("text");
    case "skill": return `${s("category")}${s("category") ? ": " : ""}${list("items")}`;
    case "project": return `${s("name")}${list("technologies") ? ` (${list("technologies")})` : ""}`;
    case "education": return [s("degree"), s("institution"), s("details")].filter(Boolean).join(", ");
    case "certification": return [s("name"), s("issuer")].filter(Boolean).join(" — ");
    case "language": return `${s("language")} (${s("proficiency")})`;
    case "contact": return `${s("field")}: ${s("value")}`;
    case "metric": return s("value");
    default: return JSON.stringify(p);
  }
}

export const FRESHNESS: Record<string, string> = {
  last_24h: "Last 24 h", "1_3_days": "1–3 days", "4_7_days": "4–7 days", older: "Older",
  unknown: "Date unknown",
};
