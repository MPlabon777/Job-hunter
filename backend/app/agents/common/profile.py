"""A typed snapshot of what the user has verified: the only input generators may draw from."""

import re
import uuid
from datetime import date
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import FactKind
from app.db.models import ProfileFact, UserPreferences, UserProfile
from app.services.facts import verified_facts
from app.sources.normalize import extract_skills

INDUSTRY_KEYWORDS: dict[str, list[str]] = {
    "fintech": ["fintech", "payment", "payments", "banking", "financial services",
                "settlement", "card processing", "lending", "neobank"],
    "healthcare": ["healthcare", "health care", "healthtech", "patient", "patients",
                   "clinical", "medical", "hospital"],
    "identity": ["identity verification", "pki", "e-sign", "esign", "digital signature",
                 "kyc", "passport"],
    "ecommerce": ["ecommerce", "e-commerce", "retail", "online store", "marketplace",
                  "point of sale", "POS"],
    "ai": ["llm", "llms", "generative ai", "machine learning", "ai-powered",
           "artificial intelligence"],
    "logistics": ["logistics", "freight", "shipping", "supply chain"],
}
# Whole words only ("pos" is not "Postman" or "position"). All-caps entries match only in
# capitals.
_INDUSTRY_PATTERNS = {
    name: re.compile("|".join(
        (r"(?<![\w-])" + re.escape(w) + r"(?![\w-])") if w.isupper()
        else (r"(?i:(?<![\w-])" + re.escape(w) + r"(?![\w-]))") for w in words))
    for name, words in INDUSTRY_KEYWORDS.items()
}
# Benefits and equal-opportunity text says nothing about the employer's domain ("health
# insurance", "financial wellness").
_BOILERPLATE = re.compile(r"insurance|401\(?k|benefits|paid time off|\bpto\b|wellness|"
                          r"equal opportunity|parental leave|stipend|reimburse", re.I)


def industries_in(text: str, *, posting: bool = False) -> set[str]:
    if posting:
        text = "\n".join(line for line in text.splitlines() if not _BOILERPLATE.search(line))
    return {name for name, pattern in _INDUSTRY_PATTERNS.items() if pattern.search(text)}


class FactRef(BaseModel):
    id: uuid.UUID
    kind: FactKind
    text: str
    payload: dict[str, Any]
    parent_id: uuid.UUID | None = None


class CandidateProfile(BaseModel):
    user_id: uuid.UUID
    name: str | None = None
    headline: str | None = None
    location: str | None = None
    contact_email: str | None = None
    phone: str | None = None
    linkedin_url: str | None = None
    portfolio_url: str | None = None
    summary: str | None = None
    skills: dict[str, uuid.UUID] = Field(default_factory=dict)  # skill name -> fact id
    skill_fact_ids: list[uuid.UUID] = Field(default_factory=list)  # "Category: a, b" facts
    years_experience: float = 0.0
    jobs: list[FactRef] = Field(default_factory=list)
    bullets: list[FactRef] = Field(default_factory=list)
    projects: list[FactRef] = Field(default_factory=list)
    education: list[FactRef] = Field(default_factory=list)
    certifications: list[FactRef] = Field(default_factory=list)
    languages: list[FactRef] = Field(default_factory=list)
    industries: set[str] = Field(default_factory=set)
    target_titles: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    work_modes: list[str] = Field(default_factory=list)
    employment_types: list[str] = Field(default_factory=list)
    fact_texts: dict[uuid.UUID, str] = Field(default_factory=dict)


def fact_text(fact: ProfileFact) -> str:
    p = fact.payload
    match fact.kind:
        case FactKind.JOB:
            return f"{p.get('title', '')} at {p.get('company', '')}".strip()
        case FactKind.BULLET | FactKind.SUMMARY:
            return str(p.get("text", ""))
        case FactKind.SKILL:
            return f"{p.get('category', '')}: {', '.join(p.get('items', []))}".strip(": ")
        case FactKind.PROJECT:
            return f"{p.get('name', '')} ({', '.join(p.get('technologies', []))})"
        case FactKind.EDUCATION:
            return f"{p.get('degree', '')}, {p.get('institution', '')}".strip(", ")
        case FactKind.CERTIFICATION:
            return " — ".join(x for x in (p.get("name"), p.get("issuer")) if x)
        case FactKind.LANGUAGE:
            return f"{p.get('language', '')} ({p.get('proficiency', '')})"
        case FactKind.METRIC:
            return str(p.get("value", ""))
        case _:
            return str(p.get("value", "")) or str(p)


def _month(value: str | None, default: date) -> date:
    if not value:
        return default
    m = re.match(r"(\d{4})(?:-(\d{2}))?", value)
    if not m:
        return default
    return date(int(m.group(1)), int(m.group(2) or 1), 1)


def years_from_jobs(jobs: list[dict[str, Any]], today: date | None = None) -> float:
    """Total years covered by job date ranges, counting overlapping periods once."""
    today = today or date.today()
    spans = sorted(
        (_month(j.get("start"), today), _month(j.get("end"), today))
        for j in jobs if j.get("start")
    )
    total_months = 0
    current_start: date | None = None
    current_end: date | None = None
    for start, end in spans:
        if current_end is None or start > current_end:
            if current_start and current_end:
                total_months += (current_end.year - current_start.year) * 12 + (
                    current_end.month - current_start.month)
            current_start, current_end = start, end
        else:
            current_end = max(current_end, end)
    if current_start and current_end:
        total_months += (current_end.year - current_start.year) * 12 + (
            current_end.month - current_start.month)
    return round(total_months / 12, 1)


async def load_profile(session: AsyncSession, user_id: uuid.UUID) -> CandidateProfile:
    facts = await verified_facts(session, user_id)
    profile = await session.get(UserProfile, user_id)
    prefs = await session.get(UserPreferences, user_id)
    cp = CandidateProfile(user_id=user_id)
    if profile:
        cp.name = " ".join(x for x in (profile.first_name, profile.last_name) if x) or None
        cp.headline, cp.location, cp.summary = profile.headline, profile.location, profile.summary
        cp.contact_email, cp.phone = profile.contact_email, profile.phone
        cp.linkedin_url, cp.portfolio_url = profile.linkedin_url, profile.portfolio_url
    if prefs:
        cp.target_titles, cp.locations = prefs.target_titles, prefs.locations
        cp.work_modes, cp.employment_types = prefs.work_modes, prefs.employment_types

    corpus: list[str] = []
    for fact in facts:
        text = fact_text(fact)
        ref = FactRef(id=fact.id, kind=fact.kind, text=text, payload=fact.payload,
                      parent_id=fact.parent_id)
        cp.fact_texts[fact.id] = text
        corpus.append(text)
        match fact.kind:
            case FactKind.JOB:
                cp.jobs.append(ref)
            case FactKind.BULLET:
                cp.bullets.append(ref)
            case FactKind.PROJECT:
                cp.projects.append(ref)
                for tech in fact.payload.get("technologies", []):
                    for skill in extract_skills(tech) or [tech]:
                        cp.skills.setdefault(skill, fact.id)
            case FactKind.EDUCATION:
                cp.education.append(ref)
            case FactKind.CERTIFICATION:
                cp.certifications.append(ref)
            case FactKind.LANGUAGE:
                cp.languages.append(ref)
            case FactKind.SKILL:
                cp.skill_fact_ids.append(fact.id)
                for item in fact.payload.get("items", []):
                    for skill in extract_skills(item) or [item]:
                        cp.skills.setdefault(skill, fact.id)
                for skill in extract_skills(fact.payload.get("raw", "")):
                    cp.skills.setdefault(skill, fact.id)
            case FactKind.SUMMARY if not cp.summary:
                cp.summary = text
            case _:
                pass
        for skill in extract_skills(text):
            cp.skills.setdefault(skill, fact.id)

    cp.years_experience = years_from_jobs([j.payload for j in cp.jobs])
    cp.industries = industries_in(" ".join(corpus))
    return cp
