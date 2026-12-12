import { describe, expect, it } from "vitest";
import { factText, humanize, salary, scoreTone, timeAgo, toList } from "./format";
import { errorMessage } from "./api";

describe("format", () => {
  it("formats relative times", () => {
    const now = new Date("2026-12-12T12:00:00Z");
    expect(timeAgo("2026-12-12T11:59:30Z", now)).toBe("just now");
    expect(timeAgo("2026-12-12T11:00:00Z", now)).toBe("1 h ago");
    expect(timeAgo("2026-12-10T12:00:00Z", now)).toBe("2 d ago");
    expect(timeAgo(null, now)).toBe("unknown");
  });
  it("formats salary ranges", () => {
    expect(salary("120000", "150000", "USD")).toBe("USD 120k–150k");
    expect(salary(null, null, "USD")).toBeNull();
    expect(salary("90000", null, "EUR")).toBe("EUR from 90k");
  });
  it("maps scores to tones", () => {
    expect(scoreTone(80)).toBe("good");
    expect(scoreTone(60)).toBe("ok");
    expect(scoreTone(10)).toBe("low");
    expect(scoreTone(null)).toBe("none");
  });
  it("parses lists and labels", () => {
    expect(toList("SDET, QA Engineer\n\nTest Lead,")).toEqual(["SDET", "QA Engineer", "Test Lead"]);
    expect(humanize("pending_approval")).toBe("Pending approval");
  });
  it("renders fact payloads", () => {
    expect(factText("skill", { category: "Automation", items: ["Playwright", "Selenium"] }))
      .toBe("Automation: Playwright, Selenium");
    expect(factText("job", { title: "SDET", company: "Acme", start: "2021-01" }))
      .toBe("SDET at Acme (2021-01 – present)");
  });
  it("extracts API error messages", () => {
    expect(errorMessage({ error: { code: "conflict", message: "Busy" } }, "x")).toBe("Busy");
    expect(errorMessage({ detail: [{ loc: ["body", "email"], msg: "invalid" }] }, "x"))
      .toBe("email: invalid");
    expect(errorMessage(null, "fallback")).toBe("fallback");
  });
});
