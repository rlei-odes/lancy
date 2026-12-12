"""Ingest quality checks (lancy.quality), offline: documents built with
Docling's API, chunked by Lancy's chunker, then damaged the way parsing or
chunking can damage them."""

import dataclasses

from docling_core.types.doc import DocItemLabel, DoclingDocument, TableCell, TableData

from lancy import parsing, quality
from lancy.parsing import ParseResult, Part

MAX_TOKENS = 1024


def _table(rows: list[list[str]]) -> TableData:
    cells = [TableCell(text=text, start_row_offset_idx=r, end_row_offset_idx=r + 1, start_col_offset_idx=c,
                       end_col_offset_idx=c + 1, column_header=r == 0)
             for r, row in enumerate(rows) for c, text in enumerate(row)]
    return TableData(num_rows=len(rows), num_cols=len(rows[0]), table_cells=cells)


def _report(texts: list[str], table: list[list[str]] | None = None) -> ParseResult:
    doc = DoclingDocument(name="8D")
    doc.add_heading("8D-Bericht 2026-014")
    doc.add_heading("D4 Ursache", level=2)
    for text in texts:
        doc.add_text(label=DocItemLabel.TEXT, text=text)
    if table:
        doc.add_heading("D5 Massnahmen", level=2)
        doc.add_table(data=_table(table))
    return ParseResult([Part(doc)])


TABLE = [["Massnahme", "Termin"], ["Spannfrequenz auf 100 Hz", "31.03.2026"], ["Riemen KS 350 tauschen", "15.04.2026"]]


def _check(parsed: ParseResult, chunks=None, chars=None) -> dict:
    chunks = parsing.chunk(parsed, "kb", "8D.docx") if chunks is None else chunks
    return quality.check(parsed, chunks, chars or {}, MAX_TOKENS)


def test_a_clean_document_has_no_warnings():
    q = _check(_report(["Der Zahnriemen riss bei 160’000 Zyklen.", "Ursache: Spannfrequenz 120 Hz."], TABLE))
    assert q["warnings"] == [] and q["samples"] == {}
    assert (q["text_items"], q["tables"], q["table_cells"]) == (2, 1, 6)
    # Thousands separators between digits are no glyph.
    assert q["glyphs_in_numbers"] == 0


def test_text_and_table_cells_in_no_chunk_are_found():
    parsed = _report(["Ursache: Spannfrequenz 120 Hz. " * 20], TABLE)
    chunks = parsing.chunk(parsed, "kb", "8D.docx")
    # A serializer that dropped a cell, and a chunk that went missing.
    table_chunk = next(c for c in chunks if "Massnahme" in c.content)
    damaged = [dataclasses.replace(table_chunk, content=table_chunk.content.replace("15.04.2026", ""))]
    q = _check(parsed, damaged)
    assert q["cells_missing"] == 1 and q["samples"]["cells_missing"] == ["15.04.2026"]
    assert q["uncovered_items"] == 1 and q["uncovered_chars"] > quality.UNCOVERED_CHARS
    assert q["warnings"] == ["uncovered", "cells_missing"]


def test_garbled_text_is_found():
    q = _check(_report(["Belastung 160Ô000 Zyklen, Grenzwert 2x3 mm.", "\uf0b7 Prüfung bestanden",
                        "Ger\ue001uschpegel gemessen"] + list("ABCDEFGHIJKLMNOPQRSTUVWXY")),
               chars={"private_use": 2, "replacement_chars": 4})
    assert q["glyphs_in_numbers"] == 1 and "160Ô000" in q["samples"]["glyphs_in_numbers"][0]
    # A symbol-font bullet is no damage; a glyph inside a word is.
    assert q["private_use_in_words"] == 1
    assert q["single_char_items"] == 25
    assert q["warnings"] == ["single_char_items", "glyphs_in_numbers", "damaged_chars"]


def test_empty_oversized_and_dense_chunks_are_found():
    parsed = _report(["Ursache: Spannfrequenz 120 Hz."])
    [chunk] = parsing.chunk(parsed, "kb", "8D.docx")
    headings_only = dataclasses.replace(chunk, content="\n".join(chunk.meta["headings"]))
    oversized = dataclasses.replace(chunk, meta=chunk.meta | {"tokens": MAX_TOKENS + 1})
    # Repeated characters: many characters to a token.
    dense = dataclasses.replace(chunk, content="x" * 400, meta=chunk.meta | {"tokens": 10})
    q = _check(parsed, [chunk, headings_only, oversized, dense])
    assert (q["empty_chunks"], q["oversized_chunks"], q["dense_chunks"]) == (1, 1, 1)
    assert q["warnings"] == ["empty_chunks", "oversized_chunks", "dense_chunks"]


def test_a_heading_followed_by_another_of_its_level_is_counted_not_warned():
    doc = DoclingDocument(name="BA")
    doc.add_heading("Betriebsanleitung Mischer KM 200")
    doc.add_heading("2 Sicherheit")
    doc.add_text(label=DocItemLabel.TEXT, text="Nur mit Schutzhaube betreiben.")
    q = _check(ParseResult([Part(doc)]))
    assert q["headings_dropped"] == 1 and q["warnings"] == []
