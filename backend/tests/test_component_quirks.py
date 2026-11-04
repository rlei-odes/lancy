"""Behaviour of the components that Lancy's code depends on (BACKLOG.md,
"Regression tests for component quirks"). Each test pins one quirk: when an
upgrade changes it, the test fails, and the workaround named in the test is
checked before the upgrade is merged. Offline, on the synthetic corpora.
"""

import asyncio
import sqlite3
import threading
from pathlib import Path

import httpx
import pytest
import turso
import yaml
from docling.backend.docling_parse_backend import ThreadedDoclingParseDocumentBackend
from docling.backend.pypdfium2_backend import PyPdfiumDocumentBackend
from docling.datamodel.base_models import InputFormat
from docling.datamodel.document import InputDocument
from docling.models.factories import get_table_structure_factory
from docling.utils.otsl import parse_otsl_output
from docling_core.transforms.serializer.markdown import MarkdownParams
from haystack import Document

from lancy import language, parsing, ranking

EVAL = Path(__file__).resolve().parents[2] / "eval"
SDS_SHEET = EVAL / "corpus/sds/de/SDB_DuoFix_Epoxidkleber_Haerter.pdf"


def _backend(backend, path: Path):
    return InputDocument(path_or_stream=path, format=InputFormat.PDF, backend=backend)._backend


# ── Docling ──────────────────────────────────────────────────────────────────


def test_pypdfium2_backend_has_no_word_cells():
    """Docling's pypdfium2 backend gives text lines only; docling-parse gives
    words. lancy.tables._layer_words splits lines when there are no words."""
    pdfium = _backend(PyPdfiumDocumentBackend, SDS_SHEET)
    segmented = pdfium.load_page(0).get_segmented_page()
    assert not segmented.has_words and not segmented.word_cells
    assert segmented.textline_cells
    pdfium.unload()
    # docling-parse only iterates its pages.
    parse = _backend(ThreadedDoclingParseDocumentBackend, SDS_SHEET)
    assert next(iter(parse.iter_pages())).get_segmented_page().has_words
    parse.unload()


def test_table_plugin_loads_only_with_external_plugins():
    """lancy.tables registers through the `docling` entry point group, and
    Docling loads it only with allow_external_plugins (parsing._pdf_options)."""
    assert "lancy_vlm_table" in get_table_structure_factory(allow_external_plugins=True).registered_kind
    assert "lancy_vlm_table" not in get_table_structure_factory(allow_external_plugins=False).registered_kind


def test_otsl_parser_reads_paddleocr_open_tags():
    """PaddleOCR-VL answers in OTSL without closing tags; Docling's parser
    reads that form (recorded answer for an ECN table)."""
    answer = "<fcel>Feld<fcel>Wert<nl><fcel>Produkt<fcel>KD 40 mit Software KD-SW 2.8<nl>"
    _, cells, rows, cols = parse_otsl_output(answer)
    assert (rows, cols) == (2, 2)
    assert [c.text for c in cells] == ["Feld", "Wert", "Produkt", "KD 40 mit Software KD-SW 2.8"]


def test_markdown_serializer_escapes_html_by_default():
    """MarkdownParams escapes HTML by default ("> 13" indexed as "&gt; 13");
    parsing._ChunkSerializer switches it off."""
    assert MarkdownParams().escape_html is True


def test_email_backend_does_not_parse_attachments():
    """Docling's email backend lists attachments by name and parses none of
    them; parsing._parse converts each as a child document. When Docling
    starts parsing attachments, this fails and Lancy's own code can go."""
    # The Italian lab report comes as a PDF attachment.
    eml = EVAL / "corpus/dms/complaints/QC-2026-031_Reclamo_Valcerro.eml"
    result = parsing._parse(eml)
    assert len(result.parts) > 1, "fixture needs an email with a document attachment"
    message = result.parts[0].doc.export_to_markdown()
    attachment_text = [t.text for t in result.parts[1].doc.texts if len(t.text) > 40]
    assert attachment_text
    assert not any(t in message for t in attachment_text)


# ── Libraries ────────────────────────────────────────────────────────────────


def test_py3langid_names_golden_question_languages():
    """lancy.language has no minimum length for a question: py3langid names
    the language of every golden question correctly."""
    questions = [
        (q["question"], q["lang"])
        for name in ("sds", "dms")
        for q in yaml.safe_load((EVAL / f"golden/{name}.yaml").read_text())["questions"]
    ]
    wrong = [(text, lang) for text, lang in questions if language.detect(text) != lang]
    assert not wrong


def test_turso_wal_threads_and_sqlite_compatibility(tmp_path):
    """lancy.db: WAL by default, one connection per thread (threadsafety 1),
    readers see the committed state while a writer works, and the file opens
    with the sqlite3 tools."""
    path = str(tmp_path / "t.db")
    assert turso.threadsafety == 1
    con = turso.connect(path)
    assert con.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    con.execute("CREATE TABLE t (n INTEGER)")
    con.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(100)])
    con.commit()

    counts = []

    def read():
        c = turso.connect(path)
        counts.append(c.execute("SELECT count(*) FROM t").fetchone()[0])
        c.close()

    con.execute("INSERT INTO t VALUES (100)")  # not committed while the readers read
    threads = [threading.Thread(target=read) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    con.commit()
    con.close()
    assert counts == [100] * 4
    assert sqlite3.connect(path).execute("SELECT count(*) FROM t").fetchone()[0] == 101


def _hold_connection(path, ready, done):
    con = turso.connect(path)
    ready.set()
    done.wait()
    con.close()


def test_turso_locks_the_file_per_process(tmp_path):
    """While one process holds a connection, Turso refuses every other
    process; so the API is the only process on the app database and the
    ingest worker reports through its internal endpoints. When this changes,
    the worker could open the database itself."""
    import multiprocessing

    path = str(tmp_path / "t.db")
    turso.connect(path).close()
    ready, done = multiprocessing.Event(), multiprocessing.Event()
    holder = multiprocessing.Process(target=_hold_connection, args=(path, ready, done))
    holder.start()
    ready.wait(timeout=30)
    try:
        with pytest.raises(turso.DatabaseError, match="locked by another process"):
            turso.connect(path)
    finally:
        done.set()
        holder.join(timeout=30)
    turso.connect(path).close()


def test_vllm_ranker_raises_on_http_error_and_sets_timeout(monkeypatch):
    """JinaRanker uses httpx's 5 s default and does not check the status;
    VllmRanker passes its timeout and raises on an error response."""
    seen = {}
    real_client = httpx.AsyncClient

    def client(*args, **kwargs):
        seen["timeout"] = kwargs.get("timeout")
        return real_client(transport=httpx.MockTransport(lambda request: httpx.Response(400, json={"error": "x"})))

    monkeypatch.setattr(ranking.httpx, "AsyncClient", client)
    ranker = ranking.VllmRanker(model="m", base_url="http://vllm/v1/rerank", timeout_s=60, doc_title=False)
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(ranker.run_async(query="q", documents=[Document(content="a", meta={"doc_title": "t"})]))
    assert seen["timeout"] == 60
