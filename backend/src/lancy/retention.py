"""Data retention: how long the app database keeps what accumulates with use.

Four rules, each off (kept for good) or a period:
- conversations and answer records, by age: a conversation goes whole once
  its last turn is older than the period (with its answer records, also of a
  conversation its user deleted, which only hides it); an answer outside a
  conversation (API `/answer`) by its own age; saved document searches with
  them, by when they were last searched;
- the raw LLM exchanges kept while LLM debug is on, by the record's age (the
  record itself stays);
- the event log, by the event's age;
- batch jobs with their results, by the job's last activity (finished, or
  created when it never finished); a running job stays, and so do the saved
  question sets.

Off by default: answer records are the audit trail, and how long to keep
them is the deployment's decision. With automatic runs on, the API applies
the policy once a day; an admin can also apply it at once. Every run is an
event in the log, with its counts. Deleted rows free pages that SQLite reuses,
so the file stops growing but does not shrink (Turso has no VACUUM outside an
experimental flag). Statistics over a deleted period count only what is left.
"""

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, Field, model_validator

from lancy import db, events

logger = logging.getLogger("lancy.retention")

_KEY = "retention"
_LAST_RUN_KEY = "retention_last_run"
INTERVAL = timedelta(days=1)
_CHECK_SECONDS = 3600


class Policy(BaseModel):
    """None: kept for good."""
    auto: bool = False
    answers_months: int | None = Field(None, ge=1, le=120)
    llm_io_days: int | None = Field(None, ge=1, le=365)
    events_months: int | None = Field(None, ge=1, le=120)
    batch_months: int | None = Field(None, ge=1, le=120)

    @model_validator(mode="after")
    def _auto_needs_a_rule(self) -> "Policy":
        # Automatic runs with every rule off would run daily and do nothing.
        if self.auto and not (self.answers_months or self.llm_io_days or self.events_months or self.batch_months):
            raise ValueError("automatic runs need at least one rule")
        return self


def now() -> datetime:
    return datetime.now(UTC)


def _iso(t: datetime) -> str:
    return t.isoformat(timespec="milliseconds")


def _get(con, key: str) -> dict | None:
    row = con.execute("SELECT value FROM app_setting WHERE key = ?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def _put(con, key: str, value: dict) -> None:
    con.execute(
        "INSERT INTO app_setting VALUES (?, ?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value,"
        " updated_at = excluded.updated_at", (key, json.dumps(value), _iso(now())))


def policy() -> Policy:
    """Blocking."""
    data = db.run(lambda con: _get(con, _KEY)) or {}
    # Saved before automatic runs needed a rule: with none, they had nothing to do.
    if not (data.get("answers_months") or data.get("llm_io_days") or data.get("events_months")
            or data.get("batch_months")):
        data["auto"] = False
    return Policy(**data)


def set_policy(p: Policy) -> None:
    """Blocking."""
    db.run(lambda con: _put(con, _KEY, p.model_dump()))


def last_run() -> dict | None:
    """When the policy was last applied, by whom (the admin's user name; None:
    automatically), and what went. Blocking."""
    return db.run(lambda con: _get(con, _LAST_RUN_KEY))


def _cutoffs(p: Policy, t: datetime) -> dict[str, str | None]:
    # A month as 30 days: a cut-off a day early or late does not matter here.
    def back(days: int | None) -> str | None:
        return _iso(t - timedelta(days=days)) if days else None

    return {"answers": back(p.answers_months and p.answers_months * 30),
            "llm_io": back(p.llm_io_days),
            "events": back(p.events_months and p.events_months * 30),
            "batch": back(p.batch_months and p.batch_months * 30)}


# Each count, as a query over the cut-off: what the matching delete removes.
_OLD_CONVERSATIONS = "SELECT id FROM conversation WHERE updated_at < ?"
_OLD_BATCH_JOBS = "SELECT id FROM batch_job WHERE status != 'running' AND COALESCE(finished_at, created_at) < ?"
_COUNTS = {
    "conversations": ("answers", "SELECT COUNT(*) FROM conversation WHERE updated_at < ?"),
    # Saved searches go with the conversations, by when they were last searched.
    "searches": ("answers", "SELECT COUNT(*) FROM search WHERE updated_at < ?"),
    "answer_records": ("answers", "SELECT COUNT(*) FROM answer_record WHERE"
                                  f" conversation_id IN ({_OLD_CONVERSATIONS})"
                                  " OR (conversation_id IS NULL AND created_at < ?)"),
    "llm_exchanges": ("llm_io", "SELECT COUNT(*) FROM answer_record WHERE llm_io IS NOT NULL AND created_at < ?"),
    "events": ("events", "SELECT COUNT(*) FROM event_log WHERE created_at < ?"),
    "batch_jobs": ("batch", f"SELECT COUNT(*) FROM ({_OLD_BATCH_JOBS})"),
}


def _count(con, cut: dict[str, str | None]) -> dict[str, int]:
    out = {}
    for name, (rule, sql) in _COUNTS.items():
        c = cut[rule]
        out[name] = con.execute(sql, (c,) * sql.count("?")).fetchone()[0] if c else 0
    return out


def due(p: Policy) -> dict[str, int]:
    """What applying `p` now would remove (LLM exchanges: records that would lose theirs). Blocking."""
    cut = _cutoffs(p, now())
    return db.run(lambda con: _count(con, cut))


def apply(p: Policy, user_id: str | None = None, username: str | None = None) -> dict[str, int]:
    """Apply `p` now; `user_id` and `username` name the admin, None for an
    automatic run. Returns what was removed. Blocking."""
    t = now()
    cut = _cutoffs(p, t)

    def tx(con):
        counts = _count(con, cut)
        if c := cut["answers"]:
            con.execute(f"DELETE FROM answer_record WHERE conversation_id IN ({_OLD_CONVERSATIONS})"
                        " OR (conversation_id IS NULL AND created_at < ?)", (c, c))
            con.execute("DELETE FROM conversation WHERE updated_at < ?", (c,))
            con.execute("DELETE FROM search WHERE updated_at < ?", (c,))
        if c := cut["llm_io"]:
            con.execute("UPDATE answer_record SET llm_io = NULL WHERE llm_io IS NOT NULL AND created_at < ?", (c,))
        if c := cut["events"]:
            con.execute("DELETE FROM event_log WHERE created_at < ?", (c,))
        if c := cut["batch"]:
            con.execute(f"DELETE FROM batch_item WHERE job_id IN ({_OLD_BATCH_JOBS})", (c,))
            con.execute(f"DELETE FROM batch_job WHERE id IN ({_OLD_BATCH_JOBS})", (c,))
        _put(con, _LAST_RUN_KEY, {"at": _iso(t), "by": username, "counts": counts})
        return counts

    counts = db.run(tx)
    # Recorded after the delete, so the event log keeps the run itself.
    events.record("retention", "success", user_id=user_id, username=username, detail=counts)
    logger.info("retention applied: %s", counts)
    return counts


def _run_due() -> None:
    p = policy()
    if not p.auto:
        return
    last = last_run()
    if last and datetime.fromisoformat(last["at"]) > now() - INTERVAL:
        return
    apply(p)


async def loop() -> None:
    """Applies the policy once a day while automatic runs are on; started with the API."""
    while True:
        try:
            await asyncio.to_thread(_run_due)
        except Exception:
            # ⚠️ Logged, not raised: a failed run must not stop the API; the next check tries again.
            logger.exception("retention run failed")
            try:
                await asyncio.to_thread(events.record, "retention", "error")
            except Exception:
                # ⚠️ Logged, not raised: when the run failed on the database, so does this; the loop goes on.
                logger.exception("retention failure not recorded in the event log")
        await asyncio.sleep(_CHECK_SECONDS)
