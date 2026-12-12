"""Synthetic resumes for tests. No real person's data lives in the repository."""

import io

from docx import Document

SAMPLE_TEXT_RESUME = """JANE Q TESTER
Senior QA Engineer | Test Automation
Austin, TX 78701 • +1 (512) 555-0100 • jane.tester@example.com • linkedin.com/in/jane-tester

PROFESSIONAL SUMMARY
QA engineer with 6+ years in payments and healthcare software.

TECHNICAL SKILLS
Automation: Playwright, Selenium, Cypress
Languages: Python, TypeScript

WORK EXPERIENCE
Senior QA Engineer | Acme Payments
Jan 2021 – Present
• Built a Playwright framework that cut regression time by 35%.
• Mentored 4 junior engineers.
QA Engineer | HealthCo
Jun 2018 – Dec 2020
• Automated API tests with Postman and Newman.

EDUCATION
BSc Computer Science
State University | 2018

CERTIFICATIONS
ISTQB Foundation — ISTQB

LANGUAGES
English (Native), Spanish (Professional)
"""


def build_docx_resume() -> bytes:
    doc = Document()

    def bold(text: str) -> None:
        doc.add_paragraph().add_run(text).bold = True

    bold("JANE Q TESTER")
    doc.add_paragraph("Senior QA Engineer | Test Automation")
    doc.add_paragraph(
        "Austin, TX 78701 • +1 (512) 555-0100 • jane.tester@example.com • "
        "linkedin.com/in/jane-tester"
    )
    bold("PROFESSIONAL SUMMARY")
    doc.add_paragraph("QA engineer with 6+ years in payments and healthcare software.")
    bold("TECHNICAL SKILLS")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Test Automation"
    table.cell(0, 1).text = "Playwright, Selenium, Cypress — web and API suites"
    table.cell(1, 0).text = "Languages"
    table.cell(1, 1).text = "Python, TypeScript, SQL"
    bold("WORK HISTORY")
    p = doc.add_paragraph()
    p.add_run("Senior QA Engineer").bold = True
    p.add_run("  |  ")
    p.add_run("Acme Payments").bold = True
    doc.add_paragraph("Jan 2021 – Present")
    doc.add_paragraph("Built a Playwright framework that cut regression time by 35%.",
                      style="List Bullet")
    doc.add_paragraph("Mentored 4 junior engineers on API testing.", style="List Bullet")
    p = doc.add_paragraph()
    p.add_run("QA Engineer").bold = True
    p.add_run("  |  ")
    p.add_run("HealthCo").bold = True
    doc.add_paragraph("Jun 2018 – Dec 2020")
    doc.add_paragraph("Automated API tests with Postman and Newman.", style="List Bullet")
    bold("KEY PROJECTS")
    bold("Visual Regression Suite")
    doc.add_paragraph("Playwright | TypeScript | GitHub Actions")
    doc.add_paragraph("Added screenshot comparison to CI for 120 pages.", style="List Bullet")
    bold("EDUCATION & CERTIFICATIONS")
    bold("BSc Computer Science")
    doc.add_paragraph("State University | Graduated May 2018")
    doc.add_paragraph("ISTQB Foundation — ISTQB", style="List Bullet")
    bold("LANGUAGES")
    doc.add_paragraph("English (Native)      Spanish (Professional)")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
