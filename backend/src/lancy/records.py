"""Answer records: the audit trail of every answer, in the app database.

One row per answer: the user, the question and KB, the answer's status and
claims, every passage the model was shown (chunk ID, document, pages, score,
whether it was cited, and the text as shown, since chunk IDs change when a KB
is re-indexed), the searches behind them (the agent's included) and, with
the agent, why it stopped, its tool calls and its check of the question's
parts; the conversation it belongs to and the metadata filter, and in a document
scope how its documents were read; an open follow-up's Markdown in place of
claims; the model and prompt version, timings
and token counts; while LLM debug is on, the raw exchange with the LLM. An answer whose record
cannot be written is not returned.

An answer that fails (a model endpoint down, the token limit reached, a reply
that is not valid JSON) is recorded too, with status "failed", the
exception's class in `error` and no claims or sources: the turn stays in its
conversation, and the audit trail shows the question was asked. A reply that
was not valid JSON is kept in `llm_io`, LLM debug on or off, so it can be
reproduced. The table is defined in `lancy.db`.
"""

import json
import uuid
from datetime import UTC, datetime

from lancy import db
from lancy.answer import Answer


def _row(
    user_id: str, kb: str, question: str, a: Answer, model: str, prompt_version: str, timings_ms: dict, usage: dict,
    steps: list[dict], agent: dict | None, conversation_id: str | None, include_superseded: bool,
    llm_io: dict | None, filters: dict | None, error: str | None, reading: str | None = None,
    thinking: str | None = None,
) -> tuple:
    cited = {x.source for c in a.claims for x in c.citations} | set(a.cited)
    sources = [
        {
            "handle": h,
            "chunk_id": d.id,
            "doc": d.meta["doc"],
            "doc_title": d.meta.get("doc_title"),
            "headings": d.meta.get("headings") or [],
            "attachment": d.meta.get("attachment"),
            "page_start": d.meta.get("page_start"),
            "page_end": d.meta.get("page_end"),
            # Pushed documents: the version shown, and whether it was current.
            "doc_id": d.meta.get("doc_id"),
            "revision": d.meta.get("revision"),
            "version": d.meta.get("version"),
            "superseded": bool(d.meta.get("superseded")),
            "invalid": bool(d.meta.get("invalid")),
            "external_url": d.meta.get("external_url"),
            "also_in": d.meta.get("also_in") or [],
            "score": d.score,
            "cited": h in cited,
            "text": d.content,
        }
        for h, d in a.sources.items()
    ]
    claims = [{"text": c.text, "layout": c.layout, "citations": [vars(x) for x in c.citations]} for c in a.claims]
    return (
        uuid.uuid4().hex,
        datetime.now(UTC).isoformat(timespec="milliseconds"),
        kb,
        question,
        a.language,
        a.status,
        json.dumps(claims, ensure_ascii=False),
        a.missing,
        json.dumps(sources, ensure_ascii=False),
        model,
        prompt_version,
        json.dumps(timings_ms),
        json.dumps(usage),
        user_id,
        json.dumps(steps, ensure_ascii=False),
        json.dumps(agent, ensure_ascii=False) if agent else None,
        conversation_id,
        int(include_superseded),
        json.dumps(llm_io, ensure_ascii=False) if llm_io else None,
        json.dumps(filters, ensure_ascii=False) if filters else None,
        error,
        reading,
        thinking,
        a.form if a.form != "claims" else None,
        a.markdown or None,
        a.removed_handles if a.form != "claims" else None,
    )


_COLUMNS = [
    "id", "created_at", "kb", "question", "language", "status", "claims", "missing",
    "sources", "model", "prompt_version", "timings_ms", "usage", "user_id", "steps", "agent", "conversation_id",
    "include_superseded", "llm_io", "filters", "error", "reading", "thinking", "form", "markdown", "removed_handles",
]


async def write(
    user_id: str, kb: str, question: str, a: Answer, model: str, prompt_version: str, timings_ms: dict, usage: dict,
    steps: list[dict], agent: dict | None = None, conversation_id: str | None = None, include_superseded: bool = False,
    llm_io: dict | None = None, filters: dict | None = None, error: str | None = None, reading: str | None = None,
    thinking: str | None = None,
) -> str:
    """Store the record of one answer; returns its ID. `llm_io`: the raw LLM
    exchange, kept while LLM debug is on; `filters`: the metadata filter
    searched under; `error`: the exception's class of a failed answer;
    `reading`: in a document scope, whether its documents were read whole
    ("full") or searched ("passages"); `thinking`: the thinking level chosen
    for it (None: the deployment's)."""
    row = _row(user_id, kb, question, a, model, prompt_version, timings_ms, usage, steps, agent, conversation_id,
               include_superseded, llm_io, filters, error, reading, thinking)
    placeholders = ", ".join("?" * len(row))
    await db.run_async(
        lambda con: con.execute(f"INSERT INTO answer_record ({', '.join(_COLUMNS)}) VALUES ({placeholders})", row)
    )
    return row[0]


_JSON = {"claims", "sources", "timings_ms", "usage", "steps", "agent", "llm_io", "filters"}


def _record(row: tuple) -> dict:
    return {k: json.loads(v) if k in _JSON and v is not None else v for k, v in zip(_COLUMNS, row)}


async def get(record_id: str) -> dict | None:
    row = await db.run_async(
        lambda con: con.execute(f"SELECT {', '.join(_COLUMNS)} FROM answer_record WHERE id = ?", (record_id,)).fetchone()
    )
    return None if row is None else _record(row)


async def for_conversation(conversation_id: str) -> list[dict]:
    """The records of a conversation's turns, oldest first."""
    rows = await db.run_async(
        lambda con: con.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM answer_record WHERE conversation_id = ? ORDER BY created_at",
            (conversation_id,),
        ).fetchall()
    )
    return [_record(r) for r in rows]
