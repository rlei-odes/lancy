"""Entity & Timeline background queue and Admin Night Window (ADR 0005).

Runs inside the API process beside `retention.loop`, `batch.loop` and
`originals.loop` (Turso allows one process on the database file).

Four job kinds live in `entity_job`:
- `link_doc` / `link_entity`: deterministic linking & OpenSearch chunk tagging
- `summarize_doc` / `summarize_entity`: overnight LLM event extraction & briefs

When the Night Window is enabled:
- `mode = "all"` (recommended): all queued entity jobs wait for the window.
  Fast single-document linking during intake push still runs inline.
- `mode = "summarize_only"`: retroactive linking runs right away; only LLM
  summarization waits for the night window.

Admins can pause/resume the queue or click "Run now" to drain queued jobs
immediately outside the night window (useful in development or after an urgent
master-data push).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, time, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from opensearchpy import AsyncOpenSearch
from pydantic import BaseModel, model_validator

from lancy import db, entity_linker

logger = logging.getLogger("lancy.entity_queue")

JobKind = Literal["link_doc", "link_entity", "summarize_doc", "summarize_entity"]
BriefLanguage = Literal["auto", "de", "en", "fr", "it"]
LINK_KINDS: frozenset[str] = frozenset({"link_doc", "link_entity"})
SUMMARIZE_KINDS: frozenset[str] = frozenset({"summarize_doc", "summarize_entity"})
ALL_KINDS: frozenset[str] = LINK_KINDS | SUMMARIZE_KINDS
FINISHED_STATES: frozenset[str] = frozenset({"done", "failed", "cancelled"})

_NIGHT_WINDOW_KEY = "entity_night_window"
_PAUSED_KEY = "entity_queue_paused"
_RUN_NOW_KEY = "entity_queue_run_now"
_INTAKE_RUN_NOW_KEY = "intake_queue_run_now"
_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_POLL_S = 3.0

# Pluggable hook for Step 5 LLM summarization: (os_client, job) -> stats dict.
Summarizer = Callable[[AsyncOpenSearch, dict[str, Any]], Awaitable[dict[str, Any]]]
_summarizer: Summarizer | None = None
_wake: asyncio.Event | None = None


def register_summarizer(fn: Summarizer) -> None:
    """Register the async LLM summarization handler (wired by Step 5)."""
    global _summarizer
    _summarizer = fn


def wake() -> None:
    """Nudge the background loop so newly queued jobs or 'Run now' start promptly."""
    if _wake is not None:
        _wake.set()


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(t: datetime | None = None) -> str:
    return (t or _now()).isoformat(timespec="milliseconds")


def _parse_hhmm(value: str) -> time:
    m = _HHMM_RE.fullmatch(value.strip())
    if not m:
        raise ValueError(f"invalid time '{value}'; expected HH:MM (00:00..23:59)")
    return time(int(m.group(1)), int(m.group(2)))


class NightWindow(BaseModel):
    enabled: bool = True
    start: str = "22:00"
    end: str = "06:00"
    timezone: str = "Europe/Zurich"
    mode: Literal["all", "summarize_only"] = "all"
    # When True (and enabled=True), the Document Intake worker also waits for
    # the night window unless an admin triggers "Run now".
    include_intake: bool = False
    # Language for overnight entity context briefs ("auto" follows the sources).
    brief_language: BriefLanguage = "auto"

    @model_validator(mode="after")
    def _validate(self) -> NightWindow:
        s = _parse_hhmm(self.start)
        e = _parse_hhmm(self.end)
        if s == e:
            raise ValueError("night window start and end must differ")
        try:
            ZoneInfo(self.timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"unknown timezone '{self.timezone}'") from exc
        return self


def _get_setting(con, key: str) -> dict[str, Any] | None:
    row = con.execute("SELECT value FROM app_setting WHERE key = ?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def _put_setting(con, key: str, value: dict[str, Any] | None) -> None:
    if value is None:
        con.execute("DELETE FROM app_setting WHERE key = ?", (key,))
        return
    con.execute(
        "INSERT INTO app_setting VALUES (?, ?, ?)"
        " ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (key, json.dumps(value), _iso()),
    )


def night_window() -> NightWindow:
    """Current night-window configuration from `app_setting`. Blocking."""
    data = db.run(lambda con: _get_setting(con, _NIGHT_WINDOW_KEY))
    return NightWindow(**data) if data else NightWindow()


def set_night_window(cfg: NightWindow) -> NightWindow:
    """Persist night-window configuration. Blocking."""
    db.run(lambda con: _put_setting(con, _NIGHT_WINDOW_KEY, cfg.model_dump()))
    wake()
    return cfg


def in_window(cfg: NightWindow, now_utc: datetime | None = None) -> bool:
    """Whether `now_utc` falls inside `cfg` (always True when disabled)."""
    if not cfg.enabled:
        return True
    tz = ZoneInfo(cfg.timezone)
    local_t = (now_utc or _now()).astimezone(tz).time().replace(second=0, microsecond=0)
    start_t = _parse_hhmm(cfg.start)
    end_t = _parse_hhmm(cfg.end)
    if start_t < end_t:
        return start_t <= local_t < end_t
    # Crosses midnight, e.g. 22:00 -> 06:00.
    return local_t >= start_t or local_t < end_t


def next_window_start(cfg: NightWindow, now_utc: datetime | None = None) -> str | None:
    """ISO UTC timestamp of the next night window start, or None if disabled or currently active."""
    if not cfg.enabled or in_window(cfg, now_utc):
        return None
    tz = ZoneInfo(cfg.timezone)
    local_now = (now_utc or _now()).astimezone(tz)
    start_t = _parse_hhmm(cfg.start)
    candidate = local_now.replace(hour=start_t.hour, minute=start_t.minute, second=0, microsecond=0)
    if candidate <= local_now:
        candidate += timedelta(days=1)
    return _iso(candidate.astimezone(UTC))


def allowed_kinds(cfg: NightWindow, force_run_now: bool, now_utc: datetime | None = None) -> frozenset[str]:
    """Which job kinds may start right now."""
    if force_run_now or in_window(cfg, now_utc):
        return ALL_KINDS
    if cfg.mode == "summarize_only":
        return LINK_KINDS
    return frozenset()


def paused() -> dict[str, Any] | None:
    """`{by, at}` while the entity queue is paused, else None. Blocking."""
    return db.run(lambda con: _get_setting(con, _PAUSED_KEY))


def set_paused(is_paused: bool, by: str) -> dict[str, Any] | None:
    """Pause or resume the entity queue. Blocking."""
    val = {"by": by, "at": _iso()} if is_paused else None
    db.run(lambda con: _put_setting(con, _PAUSED_KEY, val))
    if not is_paused:
        wake()
    return val


def is_run_now() -> bool:
    """Whether an admin triggered a manual out-of-window drain. Blocking."""
    return db.run(lambda con: _get_setting(con, _RUN_NOW_KEY)) is not None


def request_run_now(by: str) -> dict[str, Any]:
    """Trigger immediate processing of queued entity jobs outside the night window. Blocking."""
    val = {"by": by, "at": _iso()}
    db.run(lambda con: _put_setting(con, _RUN_NOW_KEY, val))
    wake()
    return val


def clear_run_now() -> None:
    """Clear the manual drain flag once the queue is empty. Blocking."""
    db.run(lambda con: _put_setting(con, _RUN_NOW_KEY, None))


def is_intake_run_now() -> bool:
    """Whether an admin triggered a manual out-of-window drain for Document intake. Blocking."""
    return db.run(lambda con: _get_setting(con, _INTAKE_RUN_NOW_KEY)) is not None


def request_intake_run_now(by: str) -> dict[str, Any]:
    """Trigger immediate processing of queued document intake jobs outside the night window. Blocking."""
    val = {"by": by, "at": _iso()}
    db.run(lambda con: _put_setting(con, _INTAKE_RUN_NOW_KEY, val))
    return val


def clear_intake_run_now() -> None:
    """Clear the document intake manual drain flag once its queue is empty. Blocking."""
    db.run(lambda con: _put_setting(con, _INTAKE_RUN_NOW_KEY, None))


def intake_allowed(now_utc: datetime | None = None) -> bool:
    """Whether the Document intake worker may claim a new job right now. Blocking."""
    cfg = night_window()
    if not cfg.enabled or not cfg.include_intake:
        return True
    if in_window(cfg, now_utc):
        return True
    return is_intake_run_now()


# ── Queue CRUD ───────────────────────────────────────────────────────────────


def _job_row(row) -> dict[str, Any]:
    return {
        "id": row[0],
        "kind": row[1],
        "kb": row[2],
        "target": json.loads(row[3]),
        "state": row[4],
        "error": row[5],
        "stats": json.loads(row[6]),
        "created_at": row[7],
        "started_at": row[8],
        "finished_at": row[9],
    }


def enqueue(kind: JobKind, target: dict[str, Any], kb: str | None = None) -> str:
    """Enqueue an entity job, deduplicating identical queued/running jobs. Blocking."""
    if kind not in ALL_KINDS:
        raise ValueError(f"unknown entity job kind '{kind}'")
    target_json = json.dumps(target, sort_keys=True, ensure_ascii=False)
    now = _iso()

    def tx(con):
        existing = con.execute(
            """SELECT id FROM entity_job
               WHERE kind = ? AND COALESCE(kb, '') = COALESCE(?, '') AND target = ?
                 AND state IN ('queued', 'running')
               LIMIT 1""",
            (kind, kb, target_json),
        ).fetchone()
        if existing is not None:
            return existing[0]
        job_id = uuid.uuid4().hex
        con.execute(
            """INSERT INTO entity_job (id, kind, kb, target, state, error, stats, created_at)
               VALUES (?, ?, ?, ?, 'queued', NULL, '{}', ?)""",
            (job_id, kind, kb, target_json, now),
        )
        return job_id

    jid = db.run(tx)
    wake()
    return jid


def enqueue_entity_link(entity_id: int, type_: str, key: str, label: str | None = None, kb: str | None = None) -> str:
    """Queue a retroactive `link_entity` scan for one master data object."""
    return enqueue("link_entity", {"entity_id": entity_id, "type": type_, "key": key, "label": label}, kb=kb)


def enqueue_doc_summary(kb: str, doc: str, doc_id: str | None = None) -> str:
    """Queue overnight LLM event extraction (`summarize_doc`) for a linked document."""
    return enqueue("summarize_doc", {"kb": kb, "doc": doc, "doc_id": doc_id}, kb=kb)


def cancel_job(job_id: str) -> dict[str, Any] | None:
    """Cancel a queued job immediately. Returns the job dict, or None if not found. Blocking."""
    now = _iso()

    def tx(con):
        row = con.execute(
            "SELECT id, kind, kb, target, state, error, stats, created_at, started_at, finished_at"
            " FROM entity_job WHERE id = ?",
            (job_id,),
        ).fetchone()
        if row is None:
            return None
        if row[4] == "queued":
            con.execute(
                "UPDATE entity_job SET state = 'cancelled', finished_at = ? WHERE id = ?",
                (now, job_id),
            )
            row = con.execute(
                "SELECT id, kind, kb, target, state, error, stats, created_at, started_at, finished_at"
                " FROM entity_job WHERE id = ?",
                (job_id,),
            ).fetchone()
        return _job_row(row)

    return db.run(tx)


def retry_failed() -> int:
    """Re-queue all failed entity jobs (clearing their previous error). Blocking."""
    count = db.run(
        lambda con: con.execute(
            "UPDATE entity_job SET state = 'queued', error = NULL, started_at = NULL, finished_at = NULL"
            " WHERE state = 'failed'"
        ).rowcount
    )
    if count:
        wake()
    return count


def recover_interrupted() -> int:
    """Re-queue any jobs left `running` by a previous API process stop. Blocking."""
    return db.run(
        lambda con: con.execute(
            "UPDATE entity_job SET state = 'queued', started_at = NULL WHERE state = 'running'"
        ).rowcount
    )


def claim_next(eligible_kinds: frozenset[str]) -> dict[str, Any] | None:
    """Claim the next queued job whose kind is in `eligible_kinds`, prioritizing
    linking jobs ahead of summarization jobs. Blocking."""
    if not eligible_kinds:
        return None
    kinds = sorted(eligible_kinds)
    marks = ",".join("?" for _ in kinds)
    now = _iso()

    def tx(con):
        row = con.execute(
            f"""SELECT id, kind, kb, target, state, error, stats, created_at, started_at, finished_at
                FROM entity_job
                WHERE state = 'queued' AND kind IN ({marks})
                ORDER BY CASE WHEN kind IN ('link_doc', 'link_entity') THEN 0 ELSE 1 END,
                         created_at ASC
                LIMIT 1""",
            kinds,
        ).fetchone()
        if row is None:
            return None
        con.execute(
            "UPDATE entity_job SET state = 'running', started_at = ? WHERE id = ?",
            (now, row[0]),
        )
        job = _job_row(row)
        job["state"] = "running"
        job["started_at"] = now
        return job

    return db.run(tx)


def finish_job(job_id: str, state: Literal["done", "failed"], stats: dict[str, Any] | None = None,
               error: str | None = None) -> None:
    now = _iso()
    db.run(
        lambda con: con.execute(
            "UPDATE entity_job SET state = ?, stats = ?, error = ?, finished_at = ? WHERE id = ?",
            (state, json.dumps(stats or {}, ensure_ascii=False), error, now, job_id),
        )
    )


def overview(limit: int = 30, finished: str | None = None, now_utc: datetime | None = None) -> dict[str, Any]:
    """Summary of the Entity & Timeline Queue for Administration → Queue. Blocking."""
    if finished and finished not in FINISHED_STATES:
        raise ValueError(f"unknown finished state '{finished}'")
    now_dt = now_utc or _now()
    cutoff = _iso(now_dt - timedelta(days=1))

    def tx(con):
        nw_raw = _get_setting(con, _NIGHT_WINDOW_KEY)
        nw = NightWindow(**nw_raw) if nw_raw else NightWindow()
        p = _get_setting(con, _PAUSED_KEY)
        rn = _get_setting(con, _RUN_NOW_KEY) is not None

        q_rows = con.execute(
            "SELECT kind, count(*) FROM entity_job WHERE state = 'queued' GROUP BY kind"
        ).fetchall()
        q_by_kind = {r[0]: r[1] for r in q_rows}
        linking_q = sum(v for k, v in q_by_kind.items() if k in LINK_KINDS)
        summarizing_q = sum(v for k, v in q_by_kind.items() if k in SUMMARIZE_KINDS)

        running = [
            _job_row(r)
            for r in con.execute(
                "SELECT id, kind, kb, target, state, error, stats, created_at, started_at, finished_at"
                " FROM entity_job WHERE state = 'running' ORDER BY started_at ASC"
            ).fetchall()
        ]
        next_jobs = [
            _job_row(r)
            for r in con.execute(
                """SELECT id, kind, kb, target, state, error, stats, created_at, started_at, finished_at
                   FROM entity_job WHERE state = 'queued'
                   ORDER BY CASE WHEN kind IN ('link_doc', 'link_entity') THEN 0 ELSE 1 END,
                            created_at ASC
                   LIMIT ?""",
                (limit,),
            ).fetchall()
        ]
        day_rows = con.execute(
            "SELECT state, count(*) FROM entity_job WHERE finished_at >= ? GROUP BY state",
            (cutoff,),
        ).fetchall()
        day = {r[0]: r[1] for r in day_rows}

        fin_where = "state = ?" if finished else "state IN ('done', 'failed', 'cancelled')"
        fin_params: list[Any] = [finished, limit] if finished else [limit]
        finished_jobs = [
            _job_row(r)
            for r in con.execute(
                f"""SELECT id, kind, kb, target, state, error, stats, created_at, started_at, finished_at
                    FROM entity_job WHERE {fin_where}
                    ORDER BY finished_at DESC LIMIT ?""",
                fin_params,
            ).fetchall()
        ]
        return nw, p, rn, linking_q, summarizing_q, running, next_jobs, day, finished_jobs

    nw, p, rn, linking_q, summarizing_q, running, next_jobs, day, finished_jobs = db.run(tx)
    active_now = in_window(nw, now_dt)
    return {
        "now": _iso(now_dt),
        "paused": p,
        "run_now": rn,
        "night_window": {
            **nw.model_dump(),
            "active_now": active_now,
            "next_start": next_window_start(nw, now_dt),
        },
        "queued": {
            "total": linking_q + summarizing_q,
            "linking": linking_q,
            "summarizing": summarizing_q,
        },
        "running": running,
        "next": next_jobs,
        "last_day": {
            "done": day.get("done", 0),
            "failed": day.get("failed", 0),
            "cancelled": day.get("cancelled", 0),
        },
        "finished": finished_jobs,
    }


# ── Worker execution ─────────────────────────────────────────────────────────


async def _execute(os_client: AsyncOpenSearch, job: dict[str, Any]) -> dict[str, Any]:
    kind = job["kind"]
    target = job["target"]
    kb = job["kb"]

    match kind:
        case "link_doc":
            doc_kb = kb or target["kb"]
            res = await entity_linker.link_document(os_client, doc_kb, target["doc"])
            if res["documents"] > 0:
                await asyncio.to_thread(enqueue_doc_summary, doc_kb, target["doc"], target.get("doc_id"))
            return res
        case "link_entity":
            entity_id = int(target["entity_id"])
            candidates = await entity_linker.find_candidate_docs_for_entity(os_client, entity_id, kb=kb)
            tagged_chunks = 0
            summarized_queued = 0
            for doc_kb, doc in candidates:
                res = await entity_linker.link_document(os_client, doc_kb, doc, refresh=False)
                tagged_chunks += res["chunks_tagged"]
                if res["documents"] > 0:
                    await asyncio.to_thread(enqueue_doc_summary, doc_kb, doc)
                    summarized_queued += 1
            if tagged_chunks > 0 and hasattr(os_client, "indices"):
                from lancy.config import settings as _settings

                await os_client.indices.refresh(index=_settings().index, request_timeout=60)
            return {"candidates": len(candidates), "chunks_tagged": tagged_chunks, "summaries_queued": summarized_queued}
        case "summarize_doc" | "summarize_entity":
            if _summarizer is None:
                return {"skipped": "summarizer not configured"}
            return await _summarizer(os_client, job)
        case _:
            raise ValueError(f"unsupported entity job kind '{kind}'")


async def process_one(os_client: AsyncOpenSearch, now_utc: datetime | None = None) -> dict[str, Any] | None:
    """Attempt to claim and execute one eligible entity job. Returns the
    finished job summary, or None if paused, outside the night window, or empty."""
    if await asyncio.to_thread(paused) is not None:
        return None
    cfg = await asyncio.to_thread(night_window)
    force = await asyncio.to_thread(is_run_now)
    eligible = allowed_kinds(cfg, force, now_utc)
    if not eligible:
        return None
    job = await asyncio.to_thread(claim_next, eligible)
    if job is None:
        if force:
            await asyncio.to_thread(clear_run_now)
        return None
    try:
        stats = await _execute(os_client, job)
        await asyncio.to_thread(finish_job, job["id"], "done", stats, None)
        logger.info("entity job %s (%s) done: %s", job["id"][:8], job["kind"], stats)
        return {**job, "state": "done", "stats": stats}
    except asyncio.CancelledError:
        await asyncio.to_thread(
            lambda: db.run(
                lambda con: con.execute(
                    "UPDATE entity_job SET state = 'queued', started_at = NULL WHERE id = ?", (job["id"],)
                )
            )
        )
        raise
    except Exception as exc:
        logger.exception("entity job %s (%s) failed", job["id"][:8], job["kind"])
        await asyncio.to_thread(finish_job, job["id"], "failed", {}, f"{type(exc).__name__}: {exc}")
        return {**job, "state": "failed", "error": f"{type(exc).__name__}: {exc}"}


async def loop(os_client: AsyncOpenSearch) -> None:
    """Background runner started from `api.lifespan`."""
    global _wake
    _wake = asyncio.Event()
    recovered = await asyncio.to_thread(recover_interrupted)
    if recovered:
        logger.info("re-queued %d interrupted entity jobs", recovered)
    try:
        while True:
            _wake.clear()
            ran = await process_one(os_client)
            if ran is not None:
                continue
            try:
                await asyncio.wait_for(_wake.wait(), timeout=_POLL_S)
            except TimeoutError:
                pass
    finally:
        _wake = None
