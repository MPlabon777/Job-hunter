import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { MatchExplanation } from "./match";
import { ResumePreview } from "./documents";
import { ScoreBadge, StatusBadge } from "./ui";
import type { Match, ResumeVersion } from "@/lib/types";

const match: Match = {
  job_posting_id: "j1", hard_filter_passed: true, rejection_reasons: [], score: 82,
  category: "highly_relevant", weights_version: "w", model: null, created_at: "2026-12-12T10:00:00Z",
  criteria: {
    skills: { score: 0.9, weight: 0.3, evidence: ["Playwright satisfies Test Automation"], missing_information: [] },
    location: { score: 1, weight: 0.1, evidence: [], missing_information: ["Location not stated"] },
  },
  explanation: { confirmed_matches: ["Playwright"], not_evidenced_in_profile: ["Docker"], note: "May still be yours." },
};

describe("components", () => {
  it("explains a score with evidence and unproven skills", () => {
    render(<MatchExplanation match={match} />);
    expect(screen.getByText("Playwright satisfies Test Automation")).toBeTruthy();
    expect(screen.getByText("Docker")).toBeTruthy();
    expect(screen.getByText(/Unknown: Location not stated/)).toBeTruthy();
    expect(screen.getByText(/Rule-based score/)).toBeTruthy();
  });

  it("shows rejection reasons when hard filters fail", () => {
    render(<MatchExplanation match={{ ...match, hard_filter_passed: false, rejection_reasons: ["Company excluded"] }} />);
    expect(screen.getByText(/Filtered out by your rules: Company excluded/)).toBeTruthy();
  });

  it("renders a tailored resume and marks reworded lines", () => {
    const version = {
      id: "v1", resume_id: "r1", job_posting_id: "j1", fact_ids: ["f1"], model: "fake",
      prompt_version: "resume-v1", status: "draft", decided_at: null, created_at: "",
      content: {
        header: { name: "Jane Tester", headline: "QA", location: "Austin", email: "j@example.com", phone: null, linkedin: null },
        summary: { text: "QA engineer.", fact_ids: [] },
        skills: [{ category: "Automation", items: ["Playwright"], fact_ids: ["f2"] }],
        experience: [{ fact_id: "f3", title: "SDET", company: "Acme", start: "2021-01", end: null,
          bullets: [{ text: "Built a framework.", fact_ids: ["f1"], original_text: "Built framework" }] }],
        projects: [], education: [], certifications: [], languages: [],
        target_job: { id: "j1", title: "SDET" },
      },
    } as ResumeVersion;
    render(<ResumePreview version={version} />);
    expect(screen.getByText("Jane Tester")).toBeTruthy();
    expect(screen.getByText("reworded")).toBeTruthy();
    expect(screen.getByText(/2021-01 – Present/)).toBeTruthy();
  });

  it("labels scores and statuses", () => {
    render(<><ScoreBadge score={null} category="rejected" /><StatusBadge status="pending_approval" /></>);
    expect(screen.getByText("Filtered out")).toBeTruthy();
    expect(screen.getByText("Pending approval")).toBeTruthy();
  });
});
