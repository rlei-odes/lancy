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
        status TEXT NOT NULL,              -- answered, partial, insufficient_evidence, failed
        claims TEXT NOT NULL,              -- JSON: [{text, layout, citations: [{source, quote, quote_found}]}]; layout absent on records from before
        missing TEXT NOT NULL,
        sources TEXT NOT NULL,             -- JSON: [{handle, chunk_id, doc, attachment, page_start, page_end, doc_id, revision, version, superseded, invalid, external_url, also_in, score, cited, text}]
        model TEXT NOT NULL,
        prompt_version TEXT NOT NULL,
        timings_ms TEXT NOT NULL,          -- JSON: embed, search, rerank, generate
        usage TEXT NOT NULL,               -- JSON: token counts
        user_id TEXT,                      -- app_user.id; NULL on records from before accounts
        steps TEXT,                        -- JSON: [{query, by, passages, new, ms}]; NULL on records from before
        agent TEXT,                        -- JSON: {exit_reason, llm_steps, tool_calls, token_usage, parts}; NULL without the agent
        conversation_id TEXT,              -- conversation.id; NULL for answers outside a conversation
        include_superseded INTEGER,        -- superseded and invalid versions searched; NULL on records from before
        llm_io TEXT,                       -- JSON: {agent, answer, reply} raw LLM exchange; while LLM debug is on, and on a failed answer whose reply was not valid JSON
        filters TEXT,                      -- JSON: the metadata filter searched under (lancy.filters); NULL: none
        error TEXT,                        -- status "failed": the exception's class; NULL otherwise
        reading TEXT,                      -- a scoped turn: "full" (its documents read whole) or "passages"; NULL otherwise
        thinking TEXT,                     -- the thinking level chosen for the answer; NULL: the deployment's default
        form TEXT,                         -- "open": an open follow-up, written as Markdown (lancy.open_answer); NULL: claims
        markdown TEXT,                     -- an open follow-up's text; NULL otherwise
        removed_handles INTEGER            -- an open follow-up's citations to handles it was not given, removed
    )""",
    "CREATE INDEX IF NOT EXISTS answer_record_kb_created ON answer_record (kb, created_at)",
    # Usage and retention select by age alone, across KBs.
    "CREATE INDEX IF NOT EXISTS answer_record_created ON answer_record (created_at)",
    # A user's conversation: one KB, its turns are the answer records that
    # name it. Deleting one hides it; its answer records stay (audit trail).
    """CREATE TABLE IF NOT EXISTS conversation (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        kb TEXT NOT NULL,
        title TEXT NOT NULL,               -- the first question until renamed; empty before it
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,          -- the last turn
        deleted_at TEXT,
        filters TEXT,                      -- JSON: the metadata filter of every turn (lancy.filters); NULL: none
        documents TEXT                     -- JSON: the document scope, `doc` values; NULL: the whole KB
    )""",
    "CREATE INDEX IF NOT EXISTS conversation_user ON conversation (user_id, deleted_at, updated_at)",
    # A user's document search (lancy.searches): the query and options, the
    # result as found, and the documents checked to ask about. Deleting one
    # hides it.
    """CREATE TABLE IF NOT EXISTS search (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        kb TEXT NOT NULL,
        title TEXT NOT NULL,               -- the query until renamed
        query TEXT NOT NULL,
        filters TEXT,                      -- JSON: the metadata filter (lancy.filters); NULL: none
        include_superseded INTEGER NOT NULL,
        result TEXT NOT NULL,              -- JSON: the search's response as it was (routes.search.DocumentSearchResponse)
        checked TEXT,                      -- JSON: the documents checked to ask about; NULL: none
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,          -- the last time it was searched
        deleted_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS search_user ON search (user_id, deleted_at, updated_at)",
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
        checks TEXT,                       -- JSON: the ingest quality checks (lancy.quality); NULL before indexed
        updated_at TEXT,                   -- the last change of any kind: push, status, current, metadata
        profile TEXT,                      -- JSON: the ingest profile it was indexed under (lancy.parsing.profile)
        profile_id TEXT,                   -- its short ID; another than the current one: stale
        source_ref TEXT,                   -- the document source's reference of the file (lancy.originals); NULL: none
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
        metadata_stale INTEGER NOT NULL DEFAULT 0, -- new metadata pushed while running: set on the chunks at the end
        reason TEXT NOT NULL DEFAULT 'push', -- push (a file pushed), reindex (the stored file indexed again)
        step TEXT,                         -- indexing, superseding, while running
        pages_done INTEGER,                -- while a PDF is parsed: its pages read, of pages_total
        pages_total INTEGER,
        error TEXT,
        created_at TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS intake_job_state ON intake_job (state, created_at)",
    # The queue view (lancy.intake.queue_overview): the jobs finished lately.
    "CREATE INDEX IF NOT EXISTS intake_job_finished ON intake_job (finished_at)",
    # Accounts (lancy.auth): LDAP users are created at their first login;
    # local accounts, for development and the eval, carry a password hash.
    """CREATE TABLE IF NOT EXISTS app_user (
        id TEXT PRIMARY KEY,
        source TEXT NOT NULL,              -- ldap, local
        username TEXT NOT NULL,            -- lower case
        display_name TEXT NOT NULL,
        password_hash TEXT,                -- local accounts only
        is_admin INTEGER NOT NULL DEFAULT 0, -- LDAP: from ADMIN_GROUP at each login
        disabled INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        last_login_at TEXT,
        UNIQUE (source, username)
    )""",
    # A user's groups (lower case): LDAP users' direct groups as of their
    # last login, local accounts' as an admin set them.
    """CREATE TABLE IF NOT EXISTS user_group (
        user_id TEXT NOT NULL,
        group_name TEXT NOT NULL,
        PRIMARY KEY (user_id, group_name)
    )""",
    """CREATE TABLE IF NOT EXISTS session (
        token_hash TEXT PRIMARY KEY,       -- SHA-256 of the token; the token itself is not stored
        user_id TEXT NOT NULL,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    )""",
    # The KB registry; a KB is read by the members of its groups.
    """CREATE TABLE IF NOT EXISTS kb (
        name TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        created_at TEXT NOT NULL,
        rerank_instruction TEXT,           -- NULL: the deployment's RERANK_INSTRUCTION
        filters TEXT,                      -- JSON: [{field, required}] the KB offers as filters; NULL: none
        document_source TEXT               -- lancy.originals: the source its originals are fetched from; NULL: pushed files kept
    )""",
    """CREATE TABLE IF NOT EXISTS kb_access (
        kb TEXT NOT NULL,
        group_name TEXT NOT NULL,          -- lower case
        PRIMARY KEY (kb, group_name)
    )""",
    # Settings an admin changes at runtime (the setup page), as JSON per key;
    # they take precedence over the environment. Never credentials: those
    # stay in environment variables.
    """CREATE TABLE IF NOT EXISTS app_setting (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    # The event log (lancy.events): logins, ingestion results, retention runs.
    """CREATE TABLE IF NOT EXISTS event_log (
        id INTEGER PRIMARY KEY,            -- in order of recording
        created_at TEXT NOT NULL,          -- UTC, ISO 8601
        kind TEXT NOT NULL,                -- login, ingest, retention
        outcome TEXT NOT NULL,
        user_id TEXT,
        username TEXT,                     -- login: the name tried, lower case
        address TEXT,                      -- login: the client's address
        kb TEXT,
        subject TEXT,                      -- ingest: doc_id/revision/version
        detail TEXT                        -- JSON
    )""",
    "CREATE INDEX IF NOT EXISTS event_log_kind ON event_log (kind, created_at)",
    "CREATE INDEX IF NOT EXISTS event_log_login_user ON event_log (username, kind, outcome, created_at)",
    "CREATE INDEX IF NOT EXISTS event_log_login_address ON event_log (address, kind, outcome, created_at)",
    # The log unfiltered by kind, and retention, select by age alone.
    "CREATE INDEX IF NOT EXISTS event_log_created ON event_log (created_at)",
    # Logins under way at an OIDC provider (lancy.oidc), ten minutes each; a
    # test login keeps the settings it tries and its result.
    """CREATE TABLE IF NOT EXISTS oidc_login (
        state TEXT PRIMARY KEY,
        nonce TEXT NOT NULL,
        verifier TEXT NOT NULL,            -- PKCE code verifier
        test_by TEXT,                      -- app_user.id of the admin testing; NULL for a real login
        settings TEXT,                     -- JSON: the settings a test tries
        result TEXT,                       -- JSON: a test's steps
        created_at TEXT NOT NULL
    )""",
    # API tokens (lancy.tokens): for scripts and systems; KBs and endpoint scopes.
    """CREATE TABLE IF NOT EXISTS api_token (
        id TEXT PRIMARY KEY,
        token_hash TEXT NOT NULL UNIQUE,   -- SHA-256 of the token; the token itself is not stored
        label TEXT NOT NULL,
        all_kbs INTEGER NOT NULL,          -- 1: every KB, present and future
        scopes TEXT NOT NULL,              -- JSON: the endpoint scopes (lancy.tokens.SCOPES)
        created_at TEXT NOT NULL,
        created_by TEXT,                   -- app_user.id of the admin
        last_used_at TEXT
    )""",
    # Batch analysis (lancy.batch): jobs, one row per document, saved question sets.
    """CREATE TABLE IF NOT EXISTS batch_job (
        id TEXT PRIMARY KEY,
        owner TEXT NOT NULL,               -- app_user.id, or token:<api_token.id>
        kb TEXT NOT NULL,
        title TEXT NOT NULL,
        questions TEXT NOT NULL,           -- JSON: [{question, type, choices}]
        status TEXT NOT NULL,              -- running, stopped, done
        created_at TEXT NOT NULL,
        finished_at TEXT,
        current TEXT                       -- the document under way
    )""",
    "CREATE INDEX IF NOT EXISTS batch_job_owner ON batch_job (owner, created_at)",
    """CREATE TABLE IF NOT EXISTS batch_item (
        job_id TEXT NOT NULL,
        position INTEGER NOT NULL,
        doc TEXT NOT NULL,
        status TEXT NOT NULL,              -- pending, ok, too_long, not_found, error
        answers TEXT,                      -- JSON: per question {answer, quote, quote_found}; direct mode: [{answer: markdown}]
        tokens INTEGER,                    -- the document's prompt in the model's tokens
        parts INTEGER,                     -- read in this many parts
        ms INTEGER,
        error TEXT,
        meta TEXT,                         -- JSON: model, prompt_version, usage, llm_io while LLM debug is on
        finished_at TEXT,
        PRIMARY KEY (job_id, position)
    )""",
    """CREATE TABLE IF NOT EXISTS batch_question_set (
        owner TEXT NOT NULL,
        name TEXT NOT NULL,
        questions TEXT NOT NULL,           -- JSON: [{question, type, choices}]
        updated_at TEXT NOT NULL,
        PRIMARY KEY (owner, name)
    )""",
    """CREATE TABLE IF NOT EXISTS api_token_kb (
        token_id TEXT NOT NULL,
        kb TEXT NOT NULL,
        PRIMARY KEY (token_id, kb)
    )""",
]

# Columns added to a table created before them: (table, column, definition).
_ADDED_COLUMNS = [
    ("answer_record", "user_id", "TEXT"),  # NULL on records from before accounts
    ("answer_record", "steps", "TEXT"),  # NULL on records from before the agent loop
    ("answer_record", "agent", "TEXT"),  # NULL without the agent
    ("kb", "rerank_instruction", "TEXT"),  # NULL: the deployment's default
    ("answer_record", "conversation_id", "TEXT"),  # NULL outside a conversation
    ("answer_record", "include_superseded", "INTEGER"),  # NULL on records from before
    ("answer_record", "llm_io", "TEXT"),  # only while LLM debug is on
    ("kb", "filters", "TEXT"),  # NULL: no filters
    ("conversation", "filters", "TEXT"),  # NULL: no filter
    ("conversation", "documents", "TEXT"),  # NULL: the whole KB
    ("answer_record", "filters", "TEXT"),  # NULL: no filter
    ("answer_record", "error", "TEXT"),  # status "failed" only
    ("answer_record", "reading", "TEXT"),  # scoped turns only
    ("answer_record", "thinking", "TEXT"),  # NULL: the deployment's default
    ("answer_record", "form", "TEXT"),  # NULL: claims
    ("answer_record", "markdown", "TEXT"),  # open follow-ups only
    ("answer_record", "removed_handles", "INTEGER"),  # open follow-ups only
    ("batch_job", "instruction", "TEXT"),  # direct mode: the instruction (questions empty); NULL: the questions
    ("batch_job", "current_started_at", "TEXT"),  # when the document under way was started
    ("batch_question_set", "instruction", "TEXT"),  # as on batch_job
    ("document_version", "checks", "TEXT"),  # NULL: indexed before the checks
    ("intake_job", "metadata_stale", "INTEGER NOT NULL DEFAULT 0"),
    ("document_version", "updated_at", "TEXT"),  # filled from the latest date by _LATE_INDEXES
    ("document_version", "profile", "TEXT"),  # NULL: indexed before profiles, stale
    ("document_version", "profile_id", "TEXT"),
    ("intake_job", "reason", "TEXT NOT NULL DEFAULT 'push'"),
    ("document_version", "source_ref", "TEXT"),  # NULL: no reference in a document source
    ("kb", "document_source", "TEXT"),  # NULL: pushed files kept
    ("intake_job", "pages_done", "INTEGER"),
    ("intake_job", "pages_total", "INTEGER"),
]

# Indexes on added columns, created once the columns exist, and added
# columns filled for rows from before them.
_LATE_INDEXES = [
    "CREATE INDEX IF NOT EXISTS answer_record_conversation ON answer_record (conversation_id, created_at)",
    "UPDATE document_version SET updated_at = max(pushed_at, coalesce(indexed_at, ''), coalesce(deleted_at, ''))"
    " WHERE updated_at IS NULL",
    "CREATE INDEX IF NOT EXISTS document_version_updated ON document_version (kb, updated_at)",
]


BUSY_TIMEOUT_MS = 5000


def connect() -> turso.Connection:
    """A connection that waits for another one's write to end: without a
    busy timeout, concurrent writers (requests, the batch runner, retention)
    fail at once with "database is locked"."""
    path: Path = settings().app_db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    con = turso.connect(str(path))
    con.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    return con


def run(fn: Callable[[turso.Connection], T]) -> T:
    """Call `fn` with a fresh connection and commit; on an error, closing
    without commit rolls back. Blocking."""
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
    for table, column, definition in _ADDED_COLUMNS:
        if column not in {r[1] for r in con.execute(f"PRAGMA table_info({table})").fetchall()}:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    for statement in _LATE_INDEXES:
        con.execute(statement)
    _migrate_service_tokens(con)


def _migrate_service_tokens(con: turso.Connection) -> None:
    """Service tokens from before API tokens (one KB each, for the intake)
    become API tokens of that KB with the document scopes; the old table goes."""
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'service_token'").fetchone():
        return
    for token_id, token_hash, kb, label, created_at in con.execute(
            "SELECT id, token_hash, kb, label, created_at FROM service_token").fetchall():
        con.execute("INSERT INTO api_token (id, token_hash, label, all_kbs, scopes, created_at) VALUES (?, ?, ?, 0, ?, ?)",
                    (token_id, token_hash, label, '["documents:read", "documents:write"]', created_at))
        con.execute("INSERT INTO api_token_kb VALUES (?, ?)", (token_id, kb))
    con.execute("DROP TABLE service_token")


async def init() -> None:
    """Create the tables that do not exist yet."""
    await run_async(_init)
