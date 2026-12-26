"""Behaviour of the components that Lancy's code depends on (BACKLOG.md,
"Regression tests for component quirks"). Each test pins one quirk: when an
upgrade changes it, the test fails, and the workaround named in the test is
checked before the upgrade is merged. Offline, on the synthetic corpora.
"""

import asyncio
import json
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

from lancy import language, parsing, ranking, structure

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


def test_docx_formatting_splits_paragraphs_and_repeats_header_cells():
    """Docling's DOCX backend keeps a table's bold header cells as text items
    below the table, and a paragraph with a bold word as an inline group of
    three texts. lancy.structure shows each table once and the paragraph as
    one block (the citation viewer's parsed view)."""
    doc = parsing.parse(EVAL / "corpus/dms/8d/8D-2026-010_Schraubenbruch_Deckel_KM200.docx").parts[0].doc
    assert any(t.text == "Feld" and t.formatting and t.formatting.bold for t in doc.texts)
    blocks = structure.blocks(doc)
    texts = [b["text"] for b in blocks if b["kind"] == "text"]
    assert "Feld" not in texts and "" not in texts
    sentence = next(b for b in blocks if b["kind"] == "text" and "Ermüdungsbruch" in b["text"])
    assert sentence["text"].startswith("Die Bruchflächen zeigen Rastlinien, typisch für einen Ermüdungsbruch. Eine")
    assert len(sentence["refs"]) == 3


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


@pytest.mark.service
def test_table_plugin_reads_a_dms_table(monkeypatch):
    """lancy.tables in Docling's standard pipeline, with PaddleOCR-VL on
    vllm-ocr: every table of the blade specification read by the VLM (none
    left to TableFormer), the cells as in the PDF."""
    from lancy.config import settings

    monkeypatch.setenv("TABLE_VLM", "true")
    settings.cache_clear()
    parsing._converter.cache_clear()
    try:
        result = parsing._parse(EVAL / "corpus/dms/specs/SPEC_3501-1104_Kreismesser_RevC.pdf")
    finally:
        settings.cache_clear()
        parsing._converter.cache_clear()
    doc = result.parts[0].doc
    assert len(result.table_seconds) == len(doc.tables) == 3
    assert result.table_fallbacks == 0
    material, dimensions = doc.tables[0].data, doc.tables[1].data
    assert (material.num_rows, material.num_cols, dimensions.num_rows, dimensions.num_cols) == (7, 2, 6, 3)
    cells = {c.text for t in doc.tables for c in t.data.table_cells}
    assert {"X39Cr13 (1.4034) nach EN 10088-3", "Aussendurchmesser", "± 0,05 mm"} <= cells
    # The VLM writes the range's en dash (text layer "55–57") as a hyphen, and
    # the reconciliation never replaces numbers. Keyword search splits both
    # into 55 and 57, and quotes match on letters and digits only.
    assert "55-57 HRC" in cells


# ── vLLM and the models it serves ────────────────────────────────────────────


@pytest.mark.service
def test_vllm_rejects_an_over_long_rerank_input():
    """vLLM answers an input over --max-model-len with HTTP 400 instead of
    truncating it, so every chunk has to fit the reranker's budget
    (RERANK_MAX_TOKENS, the KB statistics count chunks over it)."""
    from lancy.config import settings

    s = settings()
    body = {"model": s.rerank_model, "query": "Härte", "documents": ["Härte 55 HRC " * (s.rerank_max_tokens // 2)]}
    r = httpx.post(s.rerank_url, json=body, timeout=60)
    assert r.status_code == 400
    ok = httpx.post(s.rerank_url, json={**body, "documents": ["Härte 55 HRC"]}, timeout=60)
    assert ok.status_code == 200


@pytest.mark.service
def test_haystack_passes_a_json_schema_through_to_vllm():
    """OpenAIChatGenerator hands a json_schema response_format to vLLM, which
    enforces it: lancy.answer relies on that for the handle enum. The schema
    allows one value no model would write by itself. A thinking model reasons
    first, within the same limit: the room Lancy gives it everywhere."""
    from haystack.dataclasses import ChatMessage

    from lancy import analysis, answer

    schema = {"type": "object", "additionalProperties": False, "required": ["result"],
              "properties": {"result": {"enum": ["zebra-42"]}}}
    response_format = {"type": "json_schema", "json_schema": {"name": "t", "schema": schema, "strict": True}}
    reply = asyncio.run(answer.generator().run_async(
        messages=[ChatMessage.from_user("What is 2 + 2? Answer as JSON.")],
        generation_kwargs={"response_format": response_format, "max_tokens": 50 + analysis.REASONING_TOKENS},
    ))["replies"][0]
    assert json.loads(reply.text) == {"result": "zebra-42"}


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


def test_turso_concurrent_writers_need_a_busy_timeout(tmp_path):
    """lancy.db.connect: a second writer fails at once with "database is
    locked" unless the connection sets `busy_timeout`; with it, it waits.
    When the default changes, the pragma can go."""
    path = str(tmp_path / "t.db")
    con = turso.connect(path)
    con.execute("CREATE TABLE t (n INTEGER)")
    con.commit()
    con.execute("INSERT INTO t VALUES (0)")  # a write transaction held open
    other = turso.connect(path)
    with pytest.raises(turso.OperationalError, match="database is locked"):
        other.execute("INSERT INTO t VALUES (1)")
    other.close()

    def release():
        con.commit()
        con.close()

    waiting = turso.connect(path)
    waiting.execute("PRAGMA busy_timeout = 5000")
    timer = threading.Timer(0.2, release)
    timer.start()
    waiting.execute("INSERT INTO t VALUES (1)")
    waiting.commit()
    timer.join()
    assert waiting.execute("SELECT count(*) FROM t").fetchone()[0] == 2
    waiting.close()


def test_app_db_takes_concurrent_writers(monkeypatch, tmp_path):
    """lancy.db.run from many threads at once, as requests, the batch runner
    and retention do: every write lands."""
    from lancy import db
    from lancy.config import settings

    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "lancy.db"))
    settings.cache_clear()
    try:
        asyncio.run(db.init())
        errors = []

        def write(n):
            for i in range(25):
                try:
                    db.run(lambda con, name=f"{n}-{i}": con.execute(
                        "INSERT INTO kb (name, title, created_at) VALUES (?, ?, ?)", (name, "t", "x")))
                except Exception as exc:
                    errors.append(exc)

        threads = [threading.Thread(target=write, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert errors == []
        assert db.run(lambda con: con.execute("SELECT count(*) FROM kb").fetchone()[0]) == 200
    finally:
        settings.cache_clear()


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
    ctx = multiprocessing.get_context("spawn")
    ready, done = ctx.Event(), ctx.Event()
    holder = ctx.Process(target=_hold_connection, args=(path, ready, done))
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


def test_vllm_ranker_reuses_its_connection_pool(monkeypatch):
    made = []
    real_client = httpx.AsyncClient

    def client(*args, **kwargs):
        made.append(kwargs)
        return real_client(transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"model": "m", "results": [{"index": 0, "relevance_score": 0.5}], "usage": {}})))

    monkeypatch.setattr(ranking.httpx, "AsyncClient", client)
    ranker = ranking.VllmRanker(model="m", base_url="http://vllm/v1/rerank", timeout_s=60, doc_title=False)

    async def run():
        for _ in range(3):
            await ranker.run_async(query="q", documents=[Document(content="a", meta={"doc_title": "t"})])
        await ranker.aclose()

    asyncio.run(run())
    assert len(made) == 1


def test_app_db_selects_by_age_through_an_index(app_db):
    """Usage and retention filter answer records and the event log by
    `created_at` alone; Turso's planner searches the index instead of
    reading every row (and its JSON payloads)."""
    from lancy import db

    for table in ("answer_record", "event_log"):
        plan = db.run(lambda con, t=table: con.execute(
            f"EXPLAIN QUERY PLAN SELECT COUNT(*) FROM {t} WHERE created_at < ?", ("x",)).fetchall())
        assert f"INDEX {table}_created" in plan[0][3], plan


def test_transformers_loads_no_kernels_from_the_hub():
    """transformers replaces layers with compiled kernels it downloads, by
    default; lancy/__init__.py switches that off. A private name: should it
    move, find the switch again."""
    from transformers.integrations import hub_kernels

    assert not hub_kernels._kernels_enabled()
