"""Deterministic resume parser: blocks in, structured candidate facts out.

Every fact keeps `source_span`, the exact text it came from, so a person can check it and
generators can cite it. Nothing is inferred beyond what the text says: a skill appears only
if it is written in the resume. Facts start as "extracted" and become usable once verified.
"""

import re
from dataclasses import dataclass, field
from typing import Any

from app.db.enums import FactKind
from app.documents.readers import Block, Line, TableBlock

MONTHS = {
    m: i + 1
    for i, m in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
    )
}
_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
_DATE = rf"(?:{_MONTH}\s+\d{{4}}|\d{{1,2}}/\d{{4}}|\d{{4}})"
DATE_RANGE = re.compile(
    rf"(?P<start>{_DATE})\s*(?:–|—|-|to)\s*(?P<end>{_DATE}|Present|Current|Now)", re.I
)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"\+?\d[\d\s().-]{7,}\d")
LINKEDIN = re.compile(r"(?:https?://)?(?:www\.)?linkedin\.com/in/[\w-]+/?", re.I)
URL = re.compile(r"(?:https?://)?(?:www\.)?[\w-]+\.(?:com|io|dev|me|net|org|app)(?:/[\w./-]*)?")
METRIC = re.compile(
    r"\b\d+(?:\.\d+)?\s?%|\b\d+\+?\s+(?:years?|junior|engineers?|people|clients?|teams?)\b"
    r"|\bteams? of \d+\+?|\b\d+(?:\.\d+)?[xX]\b",
    re.I,
)

SECTION_KEYWORDS: list[tuple[str, str]] = [
    ("SUMMARY", "summary"),
    ("PROFILE", "summary"),
    ("OBJECTIVE", "summary"),
    ("TOOLS", "tools"),
    ("SKILL", "skills"),
    ("EXPERIENCE", "experience"),
    ("WORK HISTORY", "experience"),
    ("EMPLOYMENT", "experience"),
    ("PROJECT", "projects"),
    ("EDUCATION", "education"),
    ("CERTIFICATION", "certifications"),
    ("LANGUAGE", "languages"),
]


@dataclass
class ParsedFact:
    kind: FactKind
    payload: dict[str, Any]
    source_span: str
    children: list["ParsedFact"] = field(default_factory=list)


@dataclass
class ParsedResume:
    contact: dict[str, str] = field(default_factory=dict)
    facts: list[ParsedFact] = field(default_factory=list)
    unparsed: list[str] = field(default_factory=list)


def parse_month(text: str) -> str | None:
    """'Oct 2021' -> '2021-10'; '2019' -> '2019'; 'Present' -> None."""
    text = text.strip()
    if re.fullmatch(r"present|current|now", text, re.I):
        return None
    if m := re.fullmatch(r"(\d{1,2})/(\d{4})", text):
        return f"{m.group(2)}-{int(m.group(1)):02d}"
    if m := re.fullmatch(r"([A-Za-z]+)\.?\s+(\d{4})", text):
        month = MONTHS.get(m.group(1)[:3].lower())
        return f"{m.group(2)}-{month:02d}" if month else m.group(2)
    if re.fullmatch(r"\d{4}", text):
        return text
    return None


def _section_for(line: Line) -> str | None:
    text = line.text.strip()
    letters = re.sub(r"[^A-Za-z]", "", text)
    if not letters or len(text) > 60 or text.upper() != text or line.bullet:
        return None
    for keyword, section in SECTION_KEYWORDS:
        if keyword in text.upper():
            return section
    return "other" if line.bold else None


def _split_items(text: str) -> list[str]:
    head = re.split(r"\s+[—–]\s+", text, maxsplit=1)[0]
    return [i.strip() for i in re.split(r",|;", head) if i.strip()]


def _metrics(text: str) -> list[ParsedFact]:
    return [
        ParsedFact(FactKind.METRIC, {"value": m.group(0).strip()}, source_span=text)
        for m in METRIC.finditer(text)
    ]


def _parse_contact(lines: list[Line], result: ParsedResume) -> None:
    if not lines:
        return
    result.contact["full_name"] = (
        lines[0].text.title() if lines[0].text.isupper() else lines[0].text
    )
    for line in lines[1:]:
        text = line.text
        if EMAIL.search(text) or PHONE.search(text) or LINKEDIN.search(text):
            if m := EMAIL.search(text):
                result.contact["email"] = m.group(0)
            if m := LINKEDIN.search(text):
                result.contact["linkedin_url"] = m.group(0)
            if m := PHONE.search(text):
                result.contact["phone"] = m.group(0).strip()
            for part in re.split(r"\s*[•|·]\s*", text):
                if (
                    part
                    and not EMAIL.search(part)
                    and not PHONE.fullmatch(part.strip())
                    and not URL.search(part)
                    and re.search(r"[A-Za-z]+,\s*[A-Z]{2}\b", part)
                ):
                    result.contact["location"] = part.strip()
        elif "headline" not in result.contact:
            result.contact["headline"] = text
    for key in ("full_name", "headline", "email", "phone", "location", "linkedin_url"):
        if key in result.contact:
            result.facts.append(
                ParsedFact(
                    FactKind.CONTACT,
                    {"field": key, "value": result.contact[key]},
                    source_span=result.contact[key],
                )
            )


def _parse_entries(blocks: list[Line], section: str, result: ParsedResume) -> None:
    """Experience, projects and education share a shape: header, meta line, bullets."""
    current: ParsedFact | None = None
    expecting_meta = False
    for line in blocks:
        if line.bullet:
            if current is None:
                result.unparsed.append(line.text)
                continue
            if section == "education":
                name, issuer = _split_cert(line.text)
                result.facts.append(
                    ParsedFact(
                        FactKind.CERTIFICATION,
                        {"name": name, "issuer": issuer},
                        source_span=line.text,
                    )
                )
                continue
            bullet = ParsedFact(
                FactKind.BULLET,
                {"text": line.text},
                source_span=line.text,
                children=_metrics(line.text),
            )
            current.children.append(bullet)
            continue

        dates = DATE_RANGE.search(line.text)
        if current is not None and expecting_meta and (dates or not line.bold):
            _apply_meta(current, line.text, dates, section)
            expecting_meta = False
            continue

        current = _start_entry(line.text, section)
        result.facts.append(current)
        expecting_meta = True
        if dates and section == "experience":
            _apply_meta(current, line.text, dates, section)


def _split_cert(text: str) -> tuple[str, str]:
    parts = re.split(r"\s+[—–]\s+", text, maxsplit=1)
    return parts[0].strip(), (parts[1].strip() if len(parts) > 1 else "")


def _start_entry(header: str, section: str) -> ParsedFact:
    clean_header = DATE_RANGE.sub("", header).strip(" |,-–—")
    if section == "experience":
        parts = [
            p.strip() for p in re.split(r"\s+\|\s+|\s+@\s+|\s+at\s+", clean_header, maxsplit=1)
        ]
        payload: dict[str, Any] = {"title": parts[0], "company": parts[1] if len(parts) > 1 else ""}
        return ParsedFact(FactKind.JOB, payload, source_span=header)
    if section == "projects":
        parts = re.split(r"\s+[—–]\s+", clean_header, maxsplit=1)
        payload = {"name": parts[0].strip(), "context": parts[1].strip() if len(parts) > 1 else ""}
        return ParsedFact(FactKind.PROJECT, payload, source_span=header)
    return ParsedFact(FactKind.EDUCATION, {"degree": clean_header}, source_span=header)


def _apply_meta(entry: ParsedFact, text: str, dates: re.Match[str] | None, section: str) -> None:
    entry.source_span = f"{entry.source_span}\n{text}"
    if section == "experience" and dates:
        entry.payload["start"] = parse_month(dates.group("start"))
        entry.payload["end"] = parse_month(dates.group("end"))
        entry.payload["current"] = entry.payload["end"] is None
    elif section == "projects":
        entry.payload["technologies"] = [t.strip() for t in text.split("|") if t.strip()]
    elif section == "education":
        parts = [p.strip() for p in text.split("|")]
        entry.payload["institution"] = parts[0]
        if len(parts) > 1:
            entry.payload["details"] = parts[1]
        if m := re.search(rf"{_MONTH}\s+\d{{4}}|\d{{4}}", text):
            entry.payload["graduated"] = parse_month(m.group(0))


def parse_blocks(blocks: list[Block]) -> ParsedResume:
    result = ParsedResume()
    header: list[Line] = []
    sections: list[tuple[str, list[Block]]] = []
    for block in blocks:
        name = _section_for(block) if isinstance(block, Line) else None
        # A bold all-caps line before any known section is the candidate's name, not a section.
        if name and (name != "other" or sections):
            sections.append((name, []))
            continue
        if sections:
            sections[-1][1].append(block)
        elif isinstance(block, Line):
            header.append(block)

    _parse_contact(header, result)

    for name, content in sections:
        lines = [b for b in content if isinstance(b, Line)]
        tables = [b for b in content if isinstance(b, TableBlock)]
        if name == "summary":
            text = " ".join(line.text for line in lines)
            if text:
                result.facts.append(ParsedFact(FactKind.SUMMARY, {"text": text}, source_span=text))
        elif name in ("skills", "tools"):
            for table in tables:
                for key, value in table.rows:
                    if name == "skills":
                        payload = {"category": key, "items": _split_items(value), "raw": value}
                    else:
                        payload = {
                            "category": "Tools",
                            "name": key,
                            "description": value,
                            "items": [key],
                        }
                    result.facts.append(
                        ParsedFact(FactKind.SKILL, payload, source_span=f"{key}: {value}")
                    )
            for line in lines:
                if name == "skills" and ":" in line.text:
                    key, value = line.text.split(":", 1)
                    result.facts.append(
                        ParsedFact(
                            FactKind.SKILL,
                            {
                                "category": key.strip(),
                                "items": _split_items(value),
                                "raw": value.strip(),
                            },
                            source_span=line.text,
                        )
                    )
                elif name == "skills" and line.bullet:
                    result.facts.append(
                        ParsedFact(
                            FactKind.SKILL,
                            {"category": "", "items": _split_items(line.text), "raw": line.text},
                            source_span=line.text,
                        )
                    )
                elif name == "tools" and not tables:
                    result.unparsed.append(line.text)
                elif name == "tools":
                    result.facts.append(
                        ParsedFact(
                            FactKind.SUMMARY,
                            {"text": line.text, "section": "tools"},
                            source_span=line.text,
                        )
                    )
        elif name in ("experience", "projects", "education"):
            _parse_entries(lines, name, result)
        elif name == "certifications":
            for line in lines:
                cert, issuer = _split_cert(line.text)
                result.facts.append(
                    ParsedFact(
                        FactKind.CERTIFICATION,
                        {"name": cert, "issuer": issuer},
                        source_span=line.text,
                    )
                )
        elif name == "languages":
            for line in lines:
                found = re.findall(r"([A-Z][\w ]*?)\s*\(([^)]+)\)", line.text)
                if not found:
                    found = [(p.strip(), "") for p in re.split(r",|;|•", line.text) if p.strip()]
                for language, proficiency in found:
                    result.facts.append(
                        ParsedFact(
                            FactKind.LANGUAGE,
                            {"language": language.strip(), "proficiency": proficiency.strip()},
                            source_span=f"{language.strip()} ({proficiency})"
                            if proficiency
                            else language.strip(),
                        )
                    )
        else:
            result.unparsed.extend(line.text for line in lines)
    return result
