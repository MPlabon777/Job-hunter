"""Truthfulness checks for generated text.

A generated sentence may rephrase its source facts but may not introduce a number, a tool or
skill, or a years-of-experience claim that the cited facts do not contain. Anything that fails
is replaced by the original fact text, so a failure can never put an unsupported claim in a
document.
"""

import re

from pydantic import BaseModel, Field

from app.sources.normalize import extract_skills

NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)?(?![\w])")
YEARS_CLAIM = re.compile(r"(\d+)\s*\+?\s*years?", re.I)


class ValidationIssue(BaseModel):
    kind: str
    detail: str


class ValidationReport(BaseModel):
    ok: bool
    issues: list[ValidationIssue] = Field(default_factory=list)


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in NUMBER.findall(text)}


def check_against_sources(
    generated: str,
    sources: list[str],
    *,
    allowed_skills: set[str] | None = None,
    max_years: float | None = None,
) -> ValidationReport:
    """`sources` are the verified fact texts the sentence cites."""
    issues: list[ValidationIssue] = []
    source_blob = " ".join(sources)
    extra_numbers = _numbers(generated) - _numbers(source_blob)
    if extra_numbers:
        issues.append(ValidationIssue(kind="number",
                                      detail=f"Numbers not in sources: {sorted(extra_numbers)}"))
    skills_allowed = set(extract_skills(source_blob)) | (allowed_skills or set())
    extra_skills = set(extract_skills(generated)) - skills_allowed
    if extra_skills:
        issues.append(ValidationIssue(kind="skill",
                                      detail=f"Skills not in sources: {sorted(extra_skills)}"))
    if max_years is not None:
        for claim in YEARS_CLAIM.findall(generated):
            if int(claim) > max_years and claim not in _numbers(source_blob):
                issues.append(ValidationIssue(kind="years",
                                              detail=f"Claims {claim} years; profile shows "
                                                     f"{max_years:g}"))
    return ValidationReport(ok=not issues, issues=issues)
