import { describe, expect, it } from "vitest";
import { filterJobs, NO_FILTERS, postedLabel } from "./feed";
import type { FeedJob } from "./types";

const now = new Date("2027-01-10T12:00:00Z");
const job = (over: Partial<FeedJob>): FeedJob => ({
  job_id: "1", title: "Senior SDET", company: "Acme", location: "Austin, TX", remote_type: "remote",
  salary_min: "100000", salary_max: "140000", salary_currency: "USD", freshness: "last_24h", score: 80,
  matched: ["Playwright"], not_shown: [], one_tap: true, by_hand_reason: null, apply_url: "https://x.example",
  liked: false, like_reasons: [], posted_at: "2027-01-08T12:00:00Z", discovered_at: "2027-01-09T12:00:00Z",
  employment_type: "full_time", company_id: null, source: "lever", attribution: null, outside: [], ...over,
});

describe("job list filters", () => {
  const jobs = [job({}), job({ job_id: "2", title: "QA Engineer", outside: ["Old"], posted_at: null, salary_min: null, salary_max: null, remote_type: "onsite", liked: true })];
  const ids = (f: Partial<typeof NO_FILTERS>) => filterJobs(jobs, { ...NO_FILTERS, ...f }, now).map((j) => j.job_id);
  it("shows everything until a filter is set", () => expect(ids({})).toEqual(["1", "2"]));
  it("matches every word against title, company, place and skills", () => {
    expect(ids({ q: "acme playwright sdet" })).toEqual(["1"]);
    expect(ids({ q: "nurse" })).toEqual([]);
    expect(filterJobs([job({ not_shown: ["Java"] })], { ...NO_FILTERS, q: "java" }, now)).toHaveLength(1);
  });
  it("narrows to jobs inside the rules, or liked", () => {
    expect(ids({ show: "fits" })).toEqual(["1"]);
    expect(ids({ show: "liked" })).toEqual(["2"]);
  });
  it("leaves out jobs that do not state what is asked", () => {
    expect(ids({ pay: "125000" })).toEqual(["1"]);
    expect(ids({ days: "3" })).toEqual(["1"]);
    expect(ids({ days: "1" })).toEqual([]);
    expect(ids({ mode: "onsite" })).toEqual(["2"]);
  });
});

describe("posting date", () => {
  it("never passes our own date off as the employer's", () => {
    expect(postedLabel(job({}), now)).toBe("Posted 2 days ago");
    expect(postedLabel(job({ posted_at: null }), now)).toBe("No posting date, found yesterday");
  });
});
