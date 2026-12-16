"""Deterministic job matching: hard filters first, then a configurable weighted score.

The LLM never decides a hard filter or the final arithmetic. It may add skill-equivalence
evidence and a responsibilities judgement (see agents/filtering), which enter here as inputs.
A skill missing from the resume is reported as "not evidenced", never as "lacking".
"""

import hashlib
import json
import re
from typing import Any

from pydantic import BaseModel, Field

from app.agents.common.profile import CandidateProfile, industries_in
from app.db.enums import MatchCategory
from app.db.models import JobPosting, UserPreferences
from app.db.models.users import DEFAULT_SCORE_WEIGHTS
from app.sources.normalize import experience_requirement, normalize_company, title_matches
from app.sources.titles import expand_titles

# A required skill is satisfied by any of these evidenced skills.
EQUIVALENTS: dict[str, set[str]] = {
    "Test Automation": {"Selenium", "Playwright", "Cypress", "Appium", "WebdriverIO", "PyTest",
                        "TestNG", "JUnit"},
    "CI/CD": {"Jenkins", "GitHub Actions", "GitLab CI"},
    "API Testing": {"Postman", "REST Assured", "GraphQL"},
    "Performance Testing": {"JMeter", "Gatling", "k6"},
    "Mobile Testing": {"Appium"},
    "SQL": {"SQL"},
    "Cucumber": {"Cucumber"},
    "Selenium": {"WebdriverIO"},
    "Git": {"GitHub Actions", "GitLab CI"},
    "AI Testing": {"AI Testing"},
}
# Words are matched in any case; abbreviations only in capitals, so "MS Teams" or "200 ms"
# are not degree requirements.
DEGREE = re.compile(r"(?i:\b(bachelor'?s?|master'?s?|degree|doctorate)\b)|"
                    r"\b(BS|B\.S\.|BSc|B\.Sc\.|BA|MS|M\.S\.|MSc|M\.Sc\.|PhD|Ph\.D\.)(?![\w.])"
                    r"(?!\s+(Teams|Office|Word|Excel|SQL|Access))")
EQUIVALENT_EXPERIENCE = re.compile(r"or (an )?equivalent( practical| professional| work)? "
                                   r"(experience|combination)", re.I)
NO_SPONSORSHIP = re.compile(
    r"(no|not|unable to|cannot|will not)\s+(provide\s+|offer\s+)?(visa\s+)?sponsor", re.I)


class CriterionScore(BaseModel):
    score: float  # 0..1
    weight: float
    evidence: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)


class MatchResult(BaseModel):
    hard_filter_passed: bool
    disqualifiers: list[str] = Field(default_factory=list)
    score: int | None = None
    category: MatchCategory
    criteria: dict[str, CriterionScore] = Field(default_factory=dict)
    confirmed_matches: list[str] = Field(default_factory=list)
    not_evidenced: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    weights_version: str = ""


class LLMAssessment(BaseModel):
    """Optional input from the LLM. Every equivalence must cite a fact the user verified."""

    equivalences: dict[str, str] = Field(default_factory=dict)  # required skill -> fact id
    responsibilities_alignment: float | None = None  # 0..1
    responsibilities_reason: str | None = None


def weights_version(weights: dict[str, float]) -> str:
    return hashlib.sha256(json.dumps(weights, sort_keys=True).encode()).hexdigest()[:16]


def required_years(text: str | None) -> int | None:
    """Lowest "N years of ... experience" the text asks for; None when it states none."""
    stated = experience_requirement(text)
    m = re.match(r"\d{1,2}", stated) if stated else None
    return int(m.group(0)) if m else None


def hard_filters(
    job: JobPosting, company: str | None, prefs: UserPreferences, needs_sponsorship: bool | None
) -> tuple[list[str], list[str]]:
    reasons: list[str] = []
    missing: list[str] = []
    if job.status == "closed":
        reasons.append("The posting is closed")
    if company and normalize_company(company) in {normalize_company(c)
                                                  for c in prefs.excluded_companies}:
        reasons.append(f"{company} is on your excluded list")
    if prefs.employment_types:
        if job.employment_type is None:
            missing.append("Employment type not stated")
        elif job.employment_type not in prefs.employment_types:
            reasons.append(f"Employment type is {job.employment_type.replace('_', ' ')}")
    if prefs.work_modes:
        if job.remote_type is None:
            missing.append("Work arrangement not stated")
        elif job.remote_type not in prefs.work_modes:
            locations = [loc.lower() for loc in prefs.locations]
            local = job.location and any(loc.split(",")[0] in job.location.lower()
                                         for loc in locations if loc)
            if not local:
                reasons.append(f"Work arrangement is {job.remote_type} outside your locations")
    if prefs.min_salary:
        if job.salary_max is None:
            missing.append("Salary not stated")
        elif job.salary_max < prefs.min_salary:
            reasons.append(f"Salary tops out at {job.salary_max:,.0f}, below your minimum")
    if needs_sponsorship and NO_SPONSORSHIP.search(job.description_text or ""):
        reasons.append("The posting says it cannot sponsor visas, and you need sponsorship")
    return reasons, missing


def score_job(
    job: JobPosting,
    company: str | None,
    profile: CandidateProfile,
    prefs: UserPreferences,
    *,
    needs_sponsorship: bool | None = None,
    llm: LLMAssessment | None = None,
) -> MatchResult:
    weights = prefs.score_weights or dict(DEFAULT_SCORE_WEIGHTS)
    disqualifiers, missing = hard_filters(job, company, prefs, needs_sponsorship)
    text = job.description_text or ""
    criteria: dict[str, CriterionScore] = {}
    confirmed: list[str] = []
    not_evidenced: list[str] = []

    # Skills: each required skill is matched directly, through an equivalent, or via the LLM
    required = job.required_skills or []
    have = set(profile.skills)
    matched_skills = 0
    valid_fact_ids = {str(i) for i in profile.fact_texts}
    for skill in required:
        if skill in have:
            matched_skills += 1
            confirmed.append(f"Skill: {skill}")
        elif EQUIVALENTS.get(skill, set()) & have:
            via = sorted(EQUIVALENTS[skill] & have)
            matched_skills += 1
            confirmed.append(f"Skill: {skill} (through {', '.join(via)})")
        elif llm and llm.equivalences.get(skill) in valid_fact_ids:
            matched_skills += 1
            fact = profile.fact_texts[next(i for i in profile.fact_texts
                                           if str(i) == llm.equivalences[skill])]
            confirmed.append(f"Skill: {skill} (equivalent experience: \"{fact[:80]}\")")
        else:
            not_evidenced.append(skill)
    if required:
        criteria["skills"] = CriterionScore(score=matched_skills / len(required),
                                            weight=weights["skills"],
                                            evidence=[f"{matched_skills} of {len(required)} "
                                                      "listed skills evidenced"])
    else:
        criteria["skills"] = CriterionScore(score=0.6, weight=weights["skills"],
                                            missing_information=["No specific skills listed"])

    # Experience
    years_needed = required_years(job.experience_requirements or text)
    if years_needed is None:
        criteria["experience"] = CriterionScore(score=0.7, weight=weights["experience"],
                                                missing_information=["Years of experience not "
                                                                     "stated"])
    else:
        ratio = min(profile.years_experience / years_needed, 1.0) if years_needed else 1.0
        criteria["experience"] = CriterionScore(
            score=ratio, weight=weights["experience"],
            evidence=[f"{profile.years_experience:g} years in your job history; "
                      f"{years_needed}+ asked"])
        if ratio >= 1:
            confirmed.append(f"Experience: {profile.years_experience:g} years ({years_needed}+ "
                             "asked)")

    # Responsibilities and role alignment
    titles = expand_titles(profile.target_titles)
    title_fit = 1.0 if title_matches(job.title, titles) else 0.4
    bullet_words = set(re.findall(r"[a-z]+", " ".join(b.text for b in profile.bullets).lower()))
    job_words = {w for w in re.findall(r"[a-z]{5,}", text.lower())}
    overlap = len(job_words & bullet_words) / max(len(job_words), 1)
    resp = 0.5 * title_fit + 0.5 * min(overlap * 2.5, 1.0)
    evidence = [f"Title {'matches' if title_fit == 1 else 'is outside'} your target roles",
                f"{overlap:.0%} of the posting's terms appear in your experience"]
    if llm and llm.responsibilities_alignment is not None:
        resp = 0.5 * resp + 0.5 * max(0.0, min(llm.responsibilities_alignment, 1.0))
        if llm.responsibilities_reason:
            evidence.append(f"AI review: {llm.responsibilities_reason}")
    criteria["responsibilities"] = CriterionScore(score=resp, weight=weights["responsibilities"],
                                                  evidence=evidence)

    # Education and certifications
    if DEGREE.search(text):
        has_degree = bool(profile.education)
        # "Degree or equivalent experience": the experience counts when it meets the ask.
        equivalent = (not has_degree and EQUIVALENT_EXPERIENCE.search(text) is not None
                      and criteria["experience"].score >= 1.0)
        criteria["education"] = CriterionScore(
            score=1.0 if has_degree or equivalent else 0.3, weight=weights["education"],
            evidence=[profile.education[0].text] if has_degree else (
                ["Degree or equivalent experience: your experience meets it"]
                if equivalent else []),
            missing_information=[] if has_degree or equivalent
            else ["No verified degree in your profile"])
        if has_degree:
            confirmed.append(f"Education: {profile.education[0].text}")
    else:
        criteria["education"] = CriterionScore(score=1.0, weight=weights["education"],
                                                evidence=["No degree requirement stated"])

    # Location and work preferences
    loc_score, loc_ev = 0.6, ["Location fit unknown"]
    job_loc = (job.location or "").lower()
    if job.remote_type == "remote" and (not prefs.work_modes or "remote" in prefs.work_modes):
        loc_score, loc_ev = 1.0, ["Remote role"]
    elif job_loc and any(loc.split(",")[0].strip().lower() in job_loc
                         for loc in (prefs.locations or [profile.location or ""]) if loc):
        loc_score, loc_ev = 1.0, [f"In your preferred area ({job.location})"]
    elif job.remote_type in ("hybrid", "onsite"):
        loc_score, loc_ev = 0.3, [f"{job.remote_type.title()} in {job.location}"]
    criteria["location"] = CriterionScore(score=loc_score, weight=weights["location"],
                                          evidence=loc_ev)
    if loc_score == 1.0:
        confirmed.append(f"Location: {loc_ev[0]}")

    # Industry relevance
    job_inds = industries_in(text, posting=True)
    preferred = {p.lower() for p in prefs.preferred_industries}
    shared = job_inds & (profile.industries | preferred)
    ind_score = 1.0 if shared else (0.5 if not job_inds else 0.4)
    criteria["industry"] = CriterionScore(
        score=ind_score, weight=weights["industry"],
        evidence=[f"Shared domain: {', '.join(sorted(shared))}"] if shared else [])
    if shared:
        confirmed.append(f"Industry: {', '.join(sorted(shared))}")

    for c in criteria.values():
        missing.extend(c.missing_information)
    total = sum(c.score * c.weight for c in criteria.values())
    score = round(total * 100)
    if disqualifiers:
        category = MatchCategory.REJECTED
    elif score >= 75:
        category = MatchCategory.HIGH
    elif score >= 55:
        category = MatchCategory.MODERATE
    else:
        category = MatchCategory.LOW
    return MatchResult(
        hard_filter_passed=not disqualifiers, disqualifiers=disqualifiers, score=score,
        category=category, criteria=criteria, confirmed_matches=confirmed,
        not_evidenced=not_evidenced, missing_information=sorted(set(missing)),
        weights_version=weights_version(weights),
    )


def explanation(result: MatchResult) -> dict[str, Any]:
    return {
        "confirmed_matches": result.confirmed_matches,
        "missing_information": result.missing_information,
        "not_evidenced_in_profile": result.not_evidenced,
        "disqualifiers": result.disqualifiers,
        "note": "Skills listed as not evidenced may still be yours; add them to your profile "
                "if so.",
    }
