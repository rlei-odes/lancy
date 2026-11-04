"""Answer records: the audit trail of every answer, in the app database.

One row per answer: the user, the question and KB, the answer's status and
claims, every passage the model was shown (chunk ID, document, pages, score,
whether it was cited, and the text as shown, since chunk IDs change when a KB
is re-indexed), the searches behind them (the agent's included) and, with
the agent, why it stopped, its tool calls and its check of the question's
parts; the model and prompt version, timings and token counts. An answer whose record
cannot be written is not returned. The table is defined in `lancy.db`.
"""

import json
import uuid
from datetime import UTC, datetime

from lancy import db
from lancy.answer import Answer


def _row(
    user_id: str, kb: str, question: str, a: Answer, model: str, prompt_version: str, timings_ms: dict, usage: dict,
    steps: list[dict], agent: dict | None,
) -> tuple:
    cited = {x.source for c in a.claims for x in c.citations}
    sources = [
        {
            "handle": h,
            "chunk_id": d.id,
            "doc": d.meta["doc"],
            "attachment": d.meta.get("attachment"),
            "page_start": d.meta.get("page_start"),
            "page_end": d.meta.get("page_end"),
            # Pushed documents: the version shown, and whether it was current.
            "doc_id": d.meta.get("doc_id"),
            "revision": d.meta.get("revision"),
            "version": d.meta.get("version"),
            "superseded": bool(d.meta.get("superseded")),
            "invalid": bool(d.meta.get("invalid")),
            "score": d.score,
            "cited": h in cited,
            "text": d.content,
        }
        for h, d in a.sources.items()
    ]
    claims = [{"text": c.text, "citations": [vars(x) for x in c.citations]} for c in a.claims]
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
    )


_COLUMNS = [
    "id", "created_at", "kb", "question", "language", "status", "claims", "missing",
    "sources", "model", "prompt_version", "timings_ms", "usage", "user_id", "steps", "agent",
]


async def write(
    user_id: str, kb: str, question: str, a: Answer, model: str, prompt_version: str, timings_ms: dict, usage: dict,
    steps: list[dict], agent: dict | None = None,
) -> str:
    """Store the record of one answer; returns its ID."""
    row = _row(user_id, kb, question, a, model, prompt_version, timings_ms, usage, steps, agent)
    placeholders = ", ".join("?" * len(row))
    await db.run_async(
        lambda con: con.execute(f"INSERT INTO answer_record ({', '.join(_COLUMNS)}) VALUES ({placeholders})", row)
    )
    return row[0]


_JSON = {"claims", "sources", "timings_ms", "usage", "steps", "agent"}


async def get(record_id: str) -> dict | None:
    row = await db.run_async(
        lambda con: con.execute(f"SELECT {', '.join(_COLUMNS)} FROM answer_record WHERE id = ?", (record_id,)).fetchone()
    )
    if row is None:
        return None
    return {k: json.loads(v) if k in _JSON and v is not None else v for k, v in zip(_COLUMNS, row)}
