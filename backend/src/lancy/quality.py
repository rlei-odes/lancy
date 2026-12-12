"""Ingest quality checks per document: what parsing and chunking may have lost
or damaged, counted after chunking and kept with the document (the intake
record of a pushed version, the corpus ingest's report), so a problem is
visible instead of silently indexed.

- Coverage: text items Docling parsed (body only: page headers and footers
  are left out by design) that are in no chunk, neither as an item a chunk is
  made of nor as text inside one. Section headings count apart: the chunker
  keeps one heading per level, so a heading followed directly by another of
  the same level (a document title, "2 Safety" before "2.1") is in no chunk's
  heading path; reported, not warned about.
- Table cells: non-empty cells of body tables with a word missing from the
  chunks made of their table (word by word: a long cell is split over
  chunks, and a rich DOCX cell's parts are serialized in their own order); for a table no chunk names (a DOCX table
  nested in a group, chunked as part of the group), from all the
  document's chunks.
- Garbled text: text items of a single letter or digit (rotated slides, text
  set vertically), an unusual character between two digits (a glyph decoded
  wrongly, `160Ô000`), and damaged characters: U+FFFD (undecodable), and
  private-use glyphs inside a word (a font without a Unicode map). Private-use
  glyphs elsewhere are mostly symbol-font bullets; counted
  (`lancy.parsing.clean`), not warned about.
- Chunk sizes: chunks without text of their own (only a heading path), over
  the token limit, or with more characters per token than text has (repeated
  characters, dot leaders, long numbers).

`warnings` names the checks over their thresholds; the thresholds are set on
the synthetic corpora and the private set (docs/eval-plan.md). Counts and
short samples only: the samples are the document's own text, shown to admins
with the document.

Over a corpus already ingested, from the parse cache (no parsing):

    python -m lancy.quality <corpus folder> --out report.json
"""

import argparse
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

from docling_core.types.doc import ContentLayer
from haystack import Document

from lancy import parsing
from lancy.config import settings
from lancy.parsing import ParseResult

# A warning when over these.
UNCOVERED_CHARS = 200  # text in no chunk, in characters
CELLS_MISSING = 1  # table cells missing from their table's chunks
SINGLE_CHAR_ITEMS = 20  # text items of one letter or digit, and ...
SINGLE_CHAR_SHARE = 0.2  # ... at least this share of all text items
GLYPHS_IN_NUMBERS = 1
DAMAGED_CHARS = 5  # U+FFFD and private-use glyphs inside words together
CHARS_PER_TOKEN = 8.0  # German and English text: about 3 to 5

SAMPLES = 3  # samples kept per check
_SAMPLE_CHARS = 80

# Between two digits: a letter, a private-use or replacement character
# outside ASCII. Thousands separators (’ ‘ ' and thin spaces) and × are
# neither.
_NUMBER_GLYPH = re.compile(r"(?<=\d)([^\x00-\x7f])(?=\d)")


# A private-use glyph between two letters.
_PRIVATE_IN_WORD = re.compile(r"(?<=[^\W\d_])[\ue000-\uf8ff](?=[^\W\d_])")


def _odd_in_number(ch: str) -> bool:
    return unicodedata.category(ch)[0] == "L" or unicodedata.category(ch) == "Co" or ch == "�"


def _letters(text: str) -> str:
    """Letters and digits only, case-folded: what a serializer may not lose."""
    return "".join(ch for ch in unicodedata.normalize("NFKC", text).casefold() if ch.isalnum())


def _sample(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= _SAMPLE_CHARS else text[:_SAMPLE_CHARS - 1] + "…"


def _body(chunk: Document) -> str:
    """A chunk's text without the heading path and an attachment's envelope
    line that `lancy.parsing.chunk` puts before it."""
    lines = chunk.content.split("\n")
    if chunk.meta.get("attachment") and lines and lines[0].startswith("["):
        lines = lines[1:]
    headings = list(chunk.meta.get("headings") or [])
    while lines and headings and lines[0] == headings[0]:
        lines, headings = lines[1:], headings[1:]
    return "\n".join(lines)


def check(parsed: ParseResult, chunks: list[Document], chars: dict[str, int], max_tokens: int) -> dict:
    """The checks for one document: its parse (cleaned), its chunks and the
    clean-up counts. Returns the counts, a few samples per check that found
    anything, and `warnings`. Blocking."""
    out = {"text_items": 0, "uncovered_items": 0, "uncovered_chars": 0, "headings_dropped": 0,
           "tables": 0, "table_cells": 0, "cells_missing": 0, "single_char_items": 0, "glyphs_in_numbers": 0,
           "private_use": chars.get("private_use", 0), "private_use_in_words": 0,
           "replacement_chars": chars.get("replacement_chars", 0),
           "chunks": len(chunks), "empty_chunks": 0, "oversized_chunks": 0, "dense_chunks": 0}
    samples: dict[str, list[str]] = {}

    def note(check_name: str, text: str) -> None:
        found = samples.setdefault(check_name, [])
        if len(found) < SAMPLES:
            found.append(_sample(text))

    for part in parsed.parts:
        mine = [c for c in chunks if c.meta.get("part", "") == (part.attachment or "")]
        refs = {ref for c in mine for ref in c.meta.get("refs") or []}
        headings = {h for c in mine for h in c.meta.get("headings") or []}
        indexed = _letters(" ".join(c.content for c in mine))
        for item, _ in part.doc.iterate_items():
            text = getattr(item, "text", None)
            if text is None:
                continue
            if item.label == "section_header" or item.label == "title":
                if item.self_ref not in refs and text not in headings and _letters(text) not in indexed:
                    out["headings_dropped"] += 1
                continue
            if not text.strip():
                continue
            out["text_items"] += 1
            if len(text.strip()) == 1 and text.strip().isalnum():
                out["single_char_items"] += 1
            for m in _PRIVATE_IN_WORD.finditer(text):
                out["private_use_in_words"] += 1
                note("damaged_chars", text[max(0, m.start() - 20):m.end() + 20])
            for m in _NUMBER_GLYPH.finditer(text):
                if _odd_in_number(m.group(1)):
                    out["glyphs_in_numbers"] += 1
                    note("glyphs_in_numbers", text[max(0, m.start() - 20):m.end() + 20])
            if item.self_ref not in refs and _letters(text) not in indexed:
                out["uncovered_items"] += 1
                out["uncovered_chars"] += len(text)
                note("uncovered", text)
        for table in part.doc.tables:
            # Page headers and footers are not chunked, by design.
            if table.content_layer != ContentLayer.BODY:
                continue
            out["tables"] += 1
            serialized = (_letters(" ".join(c.content for c in mine if table.self_ref in (c.meta.get("refs") or [])))
                          if table.self_ref in refs else indexed)
            for cell in table.data.table_cells:
                letters = _letters(cell.text)
                if not letters:
                    continue
                out["table_cells"] += 1
                if letters not in serialized and not all(_letters(w) in serialized for w in cell.text.split()):
                    out["cells_missing"] += 1
                    note("cells_missing", cell.text)

    for c in chunks:
        if not any(ch.isalnum() for ch in _body(c)):
            out["empty_chunks"] += 1
            note("empty_chunks", c.content)
        tokens = c.meta.get("tokens") or 0
        if tokens > max_tokens:
            out["oversized_chunks"] += 1
            note("oversized_chunks", c.content)
        if tokens and len(c.content) / tokens > CHARS_PER_TOKEN:
            out["dense_chunks"] += 1
            note("dense_chunks", c.content)

    warnings = []
    if out["uncovered_chars"] > UNCOVERED_CHARS:
        warnings.append("uncovered")
    if out["cells_missing"] >= CELLS_MISSING:
        warnings.append("cells_missing")
    if (out["single_char_items"] >= SINGLE_CHAR_ITEMS
            and out["single_char_items"] >= SINGLE_CHAR_SHARE * out["text_items"]):
        warnings.append("single_char_items")
    if out["glyphs_in_numbers"] >= GLYPHS_IN_NUMBERS:
        warnings.append("glyphs_in_numbers")
    if out["private_use_in_words"] + out["replacement_chars"] >= DAMAGED_CHARS:
        warnings.append("damaged_chars")
    for name in ("empty_chunks", "oversized_chunks", "dense_chunks"):
        if out[name]:
            warnings.append(name)
    return out | {"samples": samples, "warnings": warnings}


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest quality checks over a corpus, from the parse cache")
    parser.add_argument("corpus", type=Path)
    parser.add_argument("--out", type=Path, required=True, help="per-document results, samples included")
    args = parser.parse_args()
    report, not_cached, warned, totals = {}, [], Counter(), Counter()
    for path in sorted(p for p in args.corpus.rglob("*") if p.suffix.lower() in parsing.SUFFIXES):
        doc = str(path.relative_to(args.corpus))
        parsed = parsing.cached(path)
        if parsed is None:
            not_cached.append(doc)
            continue
        chars = parsing.clean(parsed)
        q = check(parsed, parsing.chunk(parsed, "kb", doc), chars, settings().chunk_max_tokens)
        report[doc] = q
        warned.update(q["warnings"])
        totals.update({k: v for k, v in q.items() if isinstance(v, int)})
    args.out.write_text(json.dumps({"documents": report, "not_cached": not_cached}, indent=1, ensure_ascii=False))
    print(f"{len(report)} documents checked, {len(not_cached)} not in the parse cache")
    print("documents warned, by check:", dict(warned.most_common()) or "none")
    print("totals:", dict(totals))


if __name__ == "__main__":
    main()
