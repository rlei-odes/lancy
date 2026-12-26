"""Plain text of a corpus document, for checking evidence quotes.

PDF pages via pdfplumber, DOCX paragraphs and tables (plus header), XLSX cells row
by row, EML subject and body plus the text of each attachment. Scanned PDFs have
no text layer; their text comes from the corpus manifest.
"""

import email
import io
from email import policy
from functools import cache
from pathlib import Path

import yaml


def pdf_pages(data: bytes) -> list[str]:
    """Page text plus each table row with its cells joined.

    Page text interleaves the lines of wrapped table cells; the row form keeps
    each cell's text contiguous, as table-aware parsers do.
    """
    import pdfplumber

    pages = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for p in pdf.pages:
            rows = [" ".join((c or "").replace("\n", " ") for c in row) for t in p.extract_tables() for row in t]
            pages.append("\n".join([p.extract_text() or "", *rows]))
    return pages


def docx_text(data: bytes) -> str:
    import docx

    d = docx.Document(io.BytesIO(data))
    parts = [p.text for s in d.sections for p in s.header.paragraphs]
    parts += [p.text for p in d.paragraphs]
    for t in d.tables:
        parts += [" ".join(c.text for c in row.cells) for row in t.rows]
    return "\n".join(parts)


def xlsx_text(data: bytes) -> str:
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    lines = []
    for ws in wb.worksheets:
        lines.append(ws.title)
        for row in ws.iter_rows(values_only=True):
            lines.append(" ".join(str(v) for v in row if v is not None))
    return "\n".join(lines)


def eml_text(data: bytes) -> str:
    msg = email.message_from_bytes(data, policy=policy.default)
    parts = [f"Subject: {msg['subject']}", msg.get_body(("plain",)).get_content()]
    for att in msg.iter_attachments():
        parts.append(text_of(att.get_filename(), att.get_content()))
    return "\n".join(parts)


def text_of(name: str, data: bytes) -> str:
    match Path(name).suffix.lower():
        case ".pdf":
            return "\n".join(pdf_pages(data))
        case ".docx":
            return docx_text(data)
        case ".xlsx":
            return xlsx_text(data)
        case ".eml":
            return eml_text(data)
        case ".md" | ".txt":
            return data.decode("utf-8", errors="replace")
        case _:
            return ""  # images and anything else carry no text


@cache
def manifest_texts(corpus_root: Path) -> dict[str, str]:
    texts = {}
    for manifest in corpus_root.glob("*.manifest.yaml"):
        for d in yaml.safe_load(manifest.read_text())["documents"]:
            if d.get("text"):
                texts[d["doc"]] = d["text"]
    return texts


@cache
def document_pages(corpus_root: Path, doc: str) -> tuple[str, ...]:
    """Pages of a PDF, or the whole text as one page for every other format."""
    if doc in manifest_texts(corpus_root):
        return (manifest_texts(corpus_root)[doc],)
    path = corpus_root / doc
    data = path.read_bytes()
    if path.suffix.lower() == ".pdf":
        return tuple(pdf_pages(data))
    return (text_of(path.name, data),)
