"""Render tailored documents to DOCX with a plain, ATS-friendly layout."""

import io
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt


def _heading(doc: Any, text: str) -> None:
    p = doc.add_paragraph()
    run = p.add_run(text.upper())
    run.bold = True
    run.font.size = Pt(11)


def _range(start: str | None, end: str | None) -> str:
    def fmt(v: str | None) -> str:
        if not v:
            return "Present"
        months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov",
                  "Dec"]
        if len(v) == 7:
            return f"{months[int(v[5:7]) - 1]} {v[:4]}"
        return v

    return f"{fmt(start)} – {fmt(end)}" if start else ""


def render_resume_docx(content: dict[str, Any]) -> bytes:
    doc = Document()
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
    contact = " • ".join(x for x in (header.get("location"), header.get("phone"),
                                     header.get("email"), header.get("linkedin")) if x)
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
            dates = _range(job.get("start"), job.get("end"))
            if dates:
                doc.add_paragraph(dates)
            for bullet in job.get("bullets", []):
                doc.add_paragraph(bullet["text"], style="List Bullet")
    if content.get("projects"):
        _heading(doc, "Key Projects")
        for project in content["projects"]:
            p = doc.add_paragraph()
            p.add_run(project.get("name", "")).bold = True
            if project.get("technologies"):
                doc.add_paragraph(" | ".join(project["technologies"]))
            for bullet in project.get("bullets", []):
                doc.add_paragraph(bullet["text"], style="List Bullet")
    if content.get("education") or content.get("certifications"):
        _heading(doc, "Education & Certifications")
        for edu in content.get("education", []):
            p = doc.add_paragraph()
            p.add_run(edu.get("degree", "")).bold = True
            details = " | ".join(x for x in (edu.get("institution"), edu.get("details")) if x)
            if details:
                doc.add_paragraph(details)
        for cert in content.get("certifications", []):
            doc.add_paragraph(cert["text"], style="List Bullet")
    if content.get("languages"):
        _heading(doc, "Languages")
        doc.add_paragraph(", ".join(lang["text"] for lang in content["languages"]))
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def render_letter_docx(text: str, name: str | None) -> bytes:
    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)
    for para in text.split("\n\n"):
        doc.add_paragraph(para.strip())
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
