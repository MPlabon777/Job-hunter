"""Render tailored documents to PDF: the same content and order as the .docx files.

The PDF is printed by the Chromium the application agent already uses, so every script and
accent works and the text stays selectable for applicant tracking systems. The page runs no
scripts and may load nothing from the network.
"""

from html import escape
from typing import Any

from playwright.async_api import async_playwright

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.logging import get_logger
from app.documents.render import _range, contact_line

log = get_logger(__name__)
CSS = """
@page { size: Letter; margin: 0.7in 0.8in; }
body { font: 10.5pt/1.4 Calibri, Carlito, "Liberation Sans", Arial, sans-serif; color: #000; }
h1 { font-size: 16pt; margin: 0; } h2 { font-size: 11pt; margin: 12pt 0 3pt; }
p { margin: 0 0 4pt; } ul { margin: 2pt 0 6pt; padding-left: 16pt; } li { margin: 0 0 2pt; }
.center { text-align: center; } .job { break-inside: avoid-page; } h2, .head { break-after: avoid; }
.letter { font-size: 11pt; } .letter p { margin: 0 0 10pt; white-space: pre-line; }
.letter h1 { font-size: 14pt; }
"""


class PdfUnavailable(AppError):
    status_code = 503
    code = "pdf_unavailable"


def _page(body: str) -> str:
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><style>{CSS}</style>'
            f"</head><body>{body}</body></html>")


def _p(text: Any, cls: str = "") -> str:
    return f'<p class="{cls}">{escape(str(text))}</p>' if text else ""


def _ul(items: list[str]) -> str:
    return "<ul>" + "".join(f"<li>{escape(i)}</li>" for i in items) + "</ul>" if items else ""


def _bold(label: str, rest: str = "") -> str:
    return f'<p class="head"><strong>{escape(label)}</strong>{escape(rest)}</p>'


def resume_html(content: dict[str, Any]) -> str:
    head = content.get("header", {})
    out = ['<div class="center">', f"<h1>{escape(head.get('name') or '')}</h1>",
           _p(head.get("headline")),
           _p(contact_line(head.get("location"), head.get("phone"), head.get("email"),
                           head.get("linkedin"), head.get("portfolio"))), "</div>"]

    def section(title: str, parts: list[str]) -> None:
        if any(parts):
            out.extend([f"<h2>{title.upper()}</h2>", *parts])

    def bullets(entry: dict[str, Any]) -> str:
        return _ul([b["text"] for b in entry.get("bullets", [])])

    section("Professional Summary", [_p(content.get("summary", {}).get("text"))])
    section("Technical Skills", [
        _bold(f"{g['category']}: " if g.get("category") else "", ", ".join(g.get("items", [])))
        for g in content.get("skills", [])])
    section("Work Experience", [
        '<div class="job">' + _bold(f"{j.get('title') or ''} | {j.get('company') or ''}")
        + _p(_range(j.get("start"), j.get("end"), j.get("current"))) + bullets(j) + "</div>"
        for j in content.get("experience", [])])
    section("Projects", [
        _bold(p.get("name") or "") + _p(" | ".join(p.get("technologies") or [])) + bullets(p)
        for p in content.get("projects", [])])
    section("Education", [
        _bold(e.get("degree") or "")
        + _p(" | ".join(x for x in (e.get("institution"), e.get("details")) if x))
        for e in content.get("education", [])])
    section("Certifications", [_ul([c["text"] for c in content.get("certifications", [])])])
    section("Languages", [_p(", ".join(x["text"] for x in content.get("languages", [])))])
    return _page("".join(out))


def letter_html(text: str, name: str | None, contact: str | None = None) -> str:
    body = "".join(_p(part.strip()) for part in text.split("\n\n"))
    head = f"<h1>{escape(name)}</h1>" if name else ""
    return _page(f'<div class="letter">{head}{_p(contact)}{body}</div>')


async def to_pdf(html: str) -> bytes:
    try:
        async with async_playwright() as p:
            # Always headless: Chromium cannot print to PDF from a visible window.
            browser = await p.chromium.launch(
                headless=True,
                executable_path=get_settings().browser_executable_path or None)
            try:
                context = await browser.new_context(java_script_enabled=False, offline=True)
                page = await context.new_page()
                await page.set_content(html)
                return await page.pdf(prefer_css_page_size=True, tagged=True)
            finally:
                await browser.close()
    except Exception as exc:
        log.warning("pdf.failed", error=type(exc).__name__)
        raise PdfUnavailable("The PDF could not be made right now. The Word file still "
                             "works.") from exc
