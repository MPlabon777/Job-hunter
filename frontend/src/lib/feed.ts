import type { FeedJob } from "./types";

export interface Filters {
  q: string; show: "all" | "fits" | "liked" | "hidden"; mode: string; days: string; pay: string; type: string;
}
export const NO_FILTERS: Filters = { q: "", show: "all", mode: "", days: "", pay: "", type: "" };

const DAY = 86_400_000;

/** The jobs that pass the filters, in the order they came. */
export function filterJobs(jobs: FeedJob[], f: Filters, now: Date = new Date()): FeedJob[] {
  const words = f.q.toLowerCase().split(/\s+/).filter(Boolean);
  return jobs.filter((j) => {
    const text = [j.title, j.company, j.location, ...j.matched, ...j.not_shown].join(" ").toLowerCase();
    if (!words.every((w) => text.includes(w))) return false;
    if (f.show === "fits" && j.outside.length) return false;
    if (f.show === "liked" && !j.liked) return false;
    if (f.mode && j.remote_type !== f.mode) return false;
    if (f.type && j.employment_type !== f.type) return false;
    if (f.days && (!j.posted_at || now.getTime() - new Date(j.posted_at).getTime() > Number(f.days) * DAY)) return false;
    if (f.pay && Number(j.salary_max ?? j.salary_min ?? 0) < Number(f.pay)) return false;
    return true;
  });
}

/** When the employer posted it. When that is unknown, say so instead of showing our own date as theirs. */
export function postedLabel(j: { posted_at: string | null; discovered_at: string }, now: Date = new Date()): string {
  const age = (iso: string) => {
    const days = Math.floor((now.getTime() - new Date(iso).getTime()) / DAY);
    return days <= 0 ? "today" : days === 1 ? "yesterday" : `${days} days ago`;
  };
  return j.posted_at ? `Posted ${age(j.posted_at)}` : `No posting date, found ${age(j.discovered_at)}`;
}
