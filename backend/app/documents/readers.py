"""Turn an uploaded resume file into a flat list of lines and tables.

The parser works on this neutral form, so DOCX, PDF and plain text share one parser.
"""

import io
import re
from dataclasses import dataclass, field

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table as DocxTable
from docx.text.paragraph import Paragraph
from pypdf import PdfReader

BULLET_CHARS = ("•", "●", "▪", "◦", "-", "–", "*", "·")

DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PDF_TYPE = "application/pdf"
TEXT_TYPE = "text/plain"
SUPPORTED_TYPES = {DOCX_TYPE, PDF_TYPE, TEXT_TYPE}


@dataclass
class Line:
    text: str
    bold: bool = False
    bullet: bool = False


@dataclass
class TableBlock:
    rows: list[tuple[str, str]] = field(default_factory=list)


Block = Line | TableBlock


def _clean(text: str) -> str:
    return re.sub(r"[ \t ]+", " ", text).strip()


def _strip_bullet(text: str) -> tuple[str, bool]:
    stripped = text.lstrip()
    for ch in BULLET_CHARS:
        if stripped.startswith(ch + " ") or (ch in "•●▪◦·" and stripped.startswith(ch)):
            return stripped[len(ch) :].strip(), True
    return text, False


def read_docx(data: bytes) -> list[Block]:
    doc = Document(io.BytesIO(data))
    blocks: list[Block] = []
    for el in doc.element.body.iterchildren():
        if el.tag == qn("w:p"):
            para = Paragraph(el, doc)
            text = _clean(para.text)
            if not text:
                continue
            bold_chars = sum(len(r.text) for r in para.runs if r.bold and r.text.strip())
            total_chars = sum(len(r.text) for r in para.runs if r.text.strip()) or 1
            numbered = el.find(".//" + qn("w:numPr")) is not None
            style = (para.style.name if para.style is not None else "") or ""
            text, char_bullet = _strip_bullet(text)
            blocks.append(
                Line(
                    text=text,
                    bold=bold_chars / total_chars > 0.6,
                    bullet=numbered or char_bullet or "List" in style,
                )
            )
        elif el.tag == qn("w:tbl"):
            table = DocxTable(el, doc)
            rows: list[tuple[str, str]] = []
            for row in table.rows:
                cells = [_clean(c.text) for c in row.cells]
                if len(cells) >= 2 and (cells[0] or cells[1]):
                    rows.append((cells[0], " ".join(c for c in cells[1:] if c)))
            blocks.append(TableBlock(rows=rows))
    return blocks


def read_text(text: str) -> list[Block]:
    blocks: list[Block] = []
    for raw in text.splitlines():
        line = _clean(raw)
        if not line:
            continue
        line, bullet = _strip_bullet(line)
        blocks.append(Line(text=line, bullet=bullet))
    return blocks


def read_pdf(data: bytes) -> list[Block]:
    reader = PdfReader(io.BytesIO(data))
    return read_text("\n".join(page.extract_text() or "" for page in reader.pages))


def read_document(data: bytes, content_type: str) -> list[Block]:
    if content_type == DOCX_TYPE:
        return read_docx(data)
    if content_type == PDF_TYPE:
        return read_pdf(data)
    if content_type == TEXT_TYPE:
        return read_text(data.decode("utf-8", errors="replace"))
    raise ValueError(f"Unsupported resume type: {content_type}")


def sniff_content_type(data: bytes, filename: str) -> str | None:
    """Decide the type from the bytes, not the client's header."""
    if data.startswith(b"%PDF-"):
        return PDF_TYPE
    if data.startswith(b"PK\x03\x04") and filename.lower().endswith(".docx"):
        return DOCX_TYPE
    if filename.lower().endswith(".txt"):
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return None
        return TEXT_TYPE
    return None
