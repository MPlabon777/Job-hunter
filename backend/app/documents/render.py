"""Render tailored documents to DOCX with a plain, ATS-friendly layout."""

import io
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt


def _heading(doc: Any, text: str) -> None:
    p = doc.add_paragraph()
    run = p.add_run(text.upper())
    run.bold = True
    run.font.size = Pt(11)


def _range(start: str | None, end: str | None, current: bool | None = None) -> str:
    def fmt(v: str | None) -> str:
        if not v:
            # "Present" only for a job the verified facts mark as current; an end date that
            # is simply unknown is left out rather than claimed.
            return "Present" if current is not False else ""
        months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov",
                  "Dec"]
        if len(v) == 7:
            return f"{months[int(v[5:7]) - 1]} {v[:4]}"
        return v

    if not start:
        return ""
    finish = fmt(end)
    return f"{fmt(start)} – {finish}" if finish else fmt(start)


def _margins(doc: Any) -> None:
    # python-docx's template has 1.25" side margins; 0.8" fits more on a page and is what
    # most resumes use.
    for section in doc.sections:
        section.left_margin = section.right_margin = Inches(0.8)
        section.top_margin = section.bottom_margin = Inches(0.7)


def render_resume_docx(content: dict[str, Any]) -> bytes:
    doc = Document()
    _margins(doc)
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(10.5)
    header = content.get("header", {})
    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = title.add_run(header.get("name") or "")
    run.bold = True
    run.font.size = Pt(16)
    if header.get("headline"):
        p = doc.add_paragraph(header["headline"])
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    contact = contact_line(header.get("location"), header.get("phone"), header.get("email"),
                           header.get("linkedin"), header.get("portfolio"))
    if contact:
        p = doc.add_paragraph(contact)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if content.get("summary", {}).get("text"):
        _heading(doc, "Professional Summary")
        doc.add_paragraph(content["summary"]["text"])
    if content.get("skills"):
        _heading(doc, "Technical Skills")
        for group in content["skills"]:
            p = doc.add_paragraph()
            if group.get("category"):
                p.add_run(f"{group['category']}: ").bold = True
            p.add_run(", ".join(group.get("items", [])))
    if content.get("experience"):
        _heading(doc, "Work Experience")
        for job in content["experience"]:
            p = doc.add_paragraph()
            p.add_run(f"{job.get('title', '')} | {job.get('company', '')}").bold = True
            dates = _range(job.get("start"), job.get("end"), job.get("current"))
            if dates:
                doc.add_paragraph(dates)
            for bullet in job.get("bullets", []):
                doc.add_paragraph(bullet["text"], style="List Bullet")
    if content.get("projects"):
        _heading(doc, "Projects")
        for project in content["projects"]:
            p = doc.add_paragraph()
            p.add_run(project.get("name", "")).bold = True
            if project.get("technologies"):
                doc.add_paragraph(" | ".join(project["technologies"]))
            for bullet in project.get("bullets", []):
                doc.add_paragraph(bullet["text"], style="List Bullet")
    if content.get("education"):
        # Standard section names, so resume parsers file each entry under the right field.
        _heading(doc, "Education")
        for edu in content.get("education", []):
            p = doc.add_paragraph()
            p.add_run(edu.get("degree", "")).bold = True
            details = " | ".join(x for x in (edu.get("institution"), edu.get("details")) if x)
            if details:
                doc.add_paragraph(details)
    if content.get("certifications"):
        _heading(doc, "Certifications")
        for cert in content.get("certifications", []):
            doc.add_paragraph(cert["text"], style="List Bullet")
    if content.get("languages"):
        _heading(doc, "Languages")
        doc.add_paragraph(", ".join(lang["text"] for lang in content["languages"]))
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def contact_line(*parts: str | None) -> str:
    return " • ".join(p for p in parts if p)


def render_letter_docx(text: str, name: str | None, contact: str | None = None) -> bytes:
    """The letter with the candidate's name and contact details at the top, in the body
    (not a page header, which many applicant tracking systems skip)."""
    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)
    _margins(doc)
    if name:
        run = doc.add_paragraph().add_run(name)
        run.bold = True
        run.font.size = Pt(14)
    if contact:
        doc.add_paragraph(contact)
    for para in text.split("\n\n"):
        doc.add_paragraph(para.strip())
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
