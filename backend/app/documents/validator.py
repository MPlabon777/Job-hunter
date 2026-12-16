"""Truthfulness checks for generated text.

A generated sentence may rephrase its source facts but may not introduce a number (in digits
or words), a tool, skill or other name, a claim of leading or managing, or a years-of-
experience claim that the cited facts do not contain. Anything that fails
is replaced by the original fact text, so a failure can never put an unsupported claim in a
document.
"""

import re

from pydantic import BaseModel, Field

from app.sources.normalize import extract_skills

# Digits, also when glued to a unit or multiplier: "35%", "$2M", "10x", "5k", "1.5".
NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)?")
YEARS_CLAIM = re.compile(r"(\d+)\s*\+?\s*years?", re.I)
WORD_NUMBERS = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7",
    "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13",
    "fourteen": "14", "fifteen": "15", "sixteen": "16", "seventeen": "17", "eighteen": "18",
    "nineteen": "19", "twenty": "20", "dozen": "12", "dozens": "dozens", "hundred": "100",
    "hundreds": "hundreds", "thousand": "1000", "thousands": "thousands", "million": "million",
    "millions": "millions", "billion": "billion", "billions": "billions", "double": "2",
    "doubled": "2", "triple": "3", "tripled": "3", "half": "half", "halved": "half",
}
WORD_NUMBER = re.compile(r"\b(" + "|".join(WORD_NUMBERS) + r")\b", re.I)
# Claims of scope or leadership: a rewrite may not make the candidate the leader, manager or
# owner of work unless the source fact says so. Each entry: what the rewrite says, and the
# word stems the source must contain for it to stand.
SCOPE_CLAIMS: dict[str, tuple[str, ...]] = {
    r"\bled\b|\bleading\b|\blead\b": ("led", "lead"),
    r"\bmanag(ed|ing|er)\b": ("manag",),
    r"\barchitect(ed|ing)?\b": ("architect",),
    r"\bspearhead(ed|ing)?\b": ("spearhead",),
    r"\bhead(ed|ing)\b": ("head",),
    r"\bdirect(ed|ing)\b": ("direct",),
    r"\bsupervis(ed|ing)\b": ("supervis",),
    r"\bmentor(ed|ing)?\b": ("mentor",),
    r"\bowned\b|\bowner\b|\bownership\b": ("own",),
    r"\bteam of\b": ("team",),
}
# A term that names something: CamelCase (GitHub), mixed letters and digits (EC2, S3), an
# acronym (AWS), or a capitalised word mid-sentence (Kafka). Tools and products outside the
# skill taxonomy are caught this way.
TERM = re.compile(r"\b(?:[A-Z][a-z]+[A-Z]\w*|[A-Za-z]+\d\w*|[A-Z]{2,}\w*)\b")
CAPITALISED = re.compile(r"(?<![.!?:\n]\s)(?<!^)\b[A-Z][a-z]{2,}\b")
COMMON_CAPITALISED = {"I", "The", "This", "My", "We", "Our", "Dear", "Sincerely", "Thank",
                      "Thanks", "Regards", "Best", "Hiring", "Team", "Manager"}


class ValidationIssue(BaseModel):
    kind: str
    detail: str


class ValidationReport(BaseModel):
    ok: bool
    issues: list[ValidationIssue] = Field(default_factory=list)


def _numbers(text: str) -> set[str]:
    found = {n.replace(",", "") for n in NUMBER.findall(text)}
    found |= {WORD_NUMBERS[w.lower()] for w in WORD_NUMBER.findall(text)}
    return found


def _terms(text: str) -> set[str]:
    terms = {t.lower() for t in TERM.findall(text)}
    for line in re.split(r"(?<=[.!?:])\s+|\n", text):
        terms |= {t.lower() for t in CAPITALISED.findall(line)
                  if t not in COMMON_CAPITALISED}
    return terms


def _words(text: str) -> set[str]:
    """Whole tokens ("ci/cd") and their parts ("ci", "cd")."""
    words = {w.lower() for w in re.findall(r"[A-Za-z][\w+#./-]*", text)}
    return words | {p for w in words for p in re.split(r"[/.-]", w) if p}


def check_against_sources(
    generated: str,
    sources: list[str],
    *,
    allowed_skills: set[str] | None = None,
    allowed_terms: list[str] | None = None,
    max_years: float | None = None,
) -> ValidationReport:
    """`sources` are the verified fact texts the sentence cites. `allowed_skills` are skills
    the candidate verifiably has. `allowed_terms` is other text whose names may be repeated
    (the company, the role, the posting): it never makes a number or a skill acceptable."""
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
    known = _words(" ".join([source_blob, *(allowed_terms or []), *skills_allowed]))
    reported = {s.lower() for s in extra_skills}
    extra_terms = {t for t in _terms(generated) if t not in known and t not in reported}
    if extra_terms:
        issues.append(ValidationIssue(kind="term",
                                      detail=f"Names not in sources: {sorted(extra_terms)}"))
    source_lower = source_blob.lower()
    for claim, stems in SCOPE_CLAIMS.items():
        hit = re.search(claim, generated, re.I)
        if hit and not any(stem in source_lower for stem in stems):
            issues.append(ValidationIssue(kind="scope",
                                          detail=f"Claims '{hit.group(0)}' without support"))
    if max_years is not None:
        for claim in YEARS_CLAIM.findall(generated):
            if int(claim) > max_years and claim not in _numbers(source_blob):
                issues.append(ValidationIssue(kind="years",
                                              detail=f"Claims {claim} years; profile shows "
                                                     f"{max_years:g}"))
    return ValidationReport(ok=not issues, issues=issues)
