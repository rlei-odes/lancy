"""The app database: Turso, embedded, SQLite-compatible (the file opens with
the sqlite3 tools). WAL mode, so reads go on while one connection writes.

A connection is not shared across threads (`threadsafety` 1): every blocking
call opens its own, run in a worker thread by its caller. One process owns the
file: while it holds a connection, Turso refuses connections from any other
process ("File is locked by another process").
"""

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

import turso

from lancy.config import settings

T = TypeVar("T")

_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS answer_record (
        id TEXT PRIMARY KEY,
        created_at TEXT NOT NULL,          -- UTC, ISO 8601
        kb TEXT NOT NULL,
        question TEXT NOT NULL,
        language TEXT NOT NULL,            -- ISO 639-1 code of the question
        status TEXT NOT NULL,
        claims TEXT NOT NULL,              -- JSON: [{text, citations: [{source, quote, quote_found}]}]
        missing TEXT NOT NULL,
        sources TEXT NOT NULL,             -- JSON: [{handle, chunk_id, doc, attachment, page_start, page_end, score, cited, text}]
        model TEXT NOT NULL,
        prompt_version TEXT NOT NULL,
        timings_ms TEXT NOT NULL,          -- JSON: embed, search, rerank, generate
        usage TEXT NOT NULL                -- JSON: token counts
    )""",
    "CREATE INDEX IF NOT EXISTS answer_record_kb_created ON answer_record (kb, created_at)",
    # One row per pushed document version; deleted ones stay as tombstones.
    """CREATE TABLE IF NOT EXISTS document_version (
        kb TEXT NOT NULL,
        doc_id TEXT NOT NULL,
        revision TEXT NOT NULL,
        version TEXT NOT NULL,
        filename TEXT NOT NULL,
        content_hash TEXT NOT NULL,        -- SHA-256 of the file
        metadata TEXT NOT NULL,            -- JSON: the fixed fields and `extra`, as pushed
        status TEXT NOT NULL,              -- pending, indexed, failed, invalid, deleted
        current INTEGER NOT NULL DEFAULT 0, -- 1 for the document's current version
        chunks INTEGER,
        error TEXT,
        pushed_at TEXT NOT NULL,
        indexed_at TEXT,
        deleted_at TEXT,
        PRIMARY KEY (kb, doc_id, revision, version)
    )""",
    # Related documents, as the DMS names them (by document ID).
    """CREATE TABLE IF NOT EXISTS document_link (
        kb TEXT NOT NULL,
        doc_id TEXT NOT NULL,
        related_id TEXT NOT NULL,
        PRIMARY KEY (kb, doc_id, related_id)
    )""",
    # The intake queue; the ingest worker takes the oldest queued job.
    """CREATE TABLE IF NOT EXISTS intake_job (
        id TEXT PRIMARY KEY,
        kb TEXT NOT NULL,
        doc_id TEXT NOT NULL,
        revision TEXT NOT NULL,
        version TEXT NOT NULL,
        delete_previous INTEGER NOT NULL,  -- delete the document's other versions once indexed
        state TEXT NOT NULL,               -- queued, running, done, failed, cancelled
        cancel_requested INTEGER NOT NULL DEFAULT 0,
        step TEXT,                         -- parsing, indexing, superseding, while running
        error TEXT,
        created_at TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS intake_job_state ON intake_job (state, created_at)",
]


def connect() -> turso.Connection:
    path: Path = settings().app_db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    return turso.connect(str(path))


def run(fn: Callable[[turso.Connection], T]) -> T:
    """Call `fn` with a fresh connection and commit. Blocking."""
    con = connect()
    try:
        result = fn(con)
        con.commit()
        return result
    finally:
        con.close()


async def run_async(fn: Callable[[turso.Connection], T]) -> T:
    """`run` in a worker thread."""
    return await asyncio.to_thread(run, fn)


def _init(con: turso.Connection) -> None:
    for statement in _SCHEMA:
        con.execute(statement)


async def init() -> None:
    """Create the tables that do not exist yet."""
    await run_async(_init)
