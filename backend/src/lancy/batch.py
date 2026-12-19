"""Batch analysis: the same questions put to many documents of a KB, one
document at a time (lancy.analysis), as a job on the server.

A job keeps its documents and questions and records each document's result
as it finishes, so the person who started it can leave and come back, and an
API restart picks the job up where it stopped (a document under way is read
again). One runner in the API process works through the running jobs, oldest
first, one document at a time: the LLM serves the chat too, and a batch must
not take all of it. Stopping a job lets the document under way finish;
continuing it reads the documents still missing and those that failed.

A job either puts its typed questions to each document (`analysis.analyze`)
or, in direct mode, one instruction (`analysis.direct`), each document's
Markdown reply its one answer; the replies download as a zip of Markdown
files.

Jobs and question sets belong to whoever created them: a user, or an API
token (`token:<id>`).
"""

import asyncio
import csv
import io
import json
import logging
import uuid
import zipfile
from datetime import UTC, datetime
from pathlib import PurePosixPath

from opensearchpy import AsyncOpenSearch

from lancy import analysis, clients, db, llm_settings
from lancy.analysis import Question

logger = logging.getLogger("lancy.batch")

MAX_DOCUMENTS = 5000
DONE = ("ok", "too_long", "not_found")  # an item with one of these is not read again

_JOB = ["id", "owner", "kb", "title", "questions", "instruction", "status", "created_at", "finished_at", "current",
        "current_started_at"]
_ITEM = ["position", "doc", "status", "answers", "tokens", "parts", "ms", "error", "finished_at"]

# Set when a job is started or continued, so the idle runner looks at once.
# Made by the runner in its own event loop: an Event binds to the first loop
# that waits on it.
_wake: asyncio.Event | None = None


def wake() -> None:
    """Called from the event loop (not a worker thread) after a job was started or continued."""
    if _wake is not None:
        _wake.set()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _job(row) -> dict:
    j = dict(zip(_JOB, row))
    j["questions"] = json.loads(j["questions"])
    # How long the document under way has been read, by the server's clock, so
    # a client counts on from it without depending on its own.
    started = j.pop("current_started_at")
    j["current_ms"] = (round((datetime.now(UTC) - datetime.fromisoformat(started)).total_seconds() * 1000)
                       if started and j["current"] else None)
    return j


def _item(row) -> dict:
    i = dict(zip(_ITEM, row))
    i["answers"] = json.loads(i["answers"]) if i["answers"] else None
    return i


def create(owner: str, kb: str, title: str, questions: list[Question], docs: list[str],
           instruction: str | None = None) -> dict:
    """A new running job, with questions or (direct mode) an instruction;
    `wake` the runner after. Blocking."""
    job_id = uuid.uuid4().hex
    docs = list(dict.fromkeys(d for d in docs if d))

    def tx(con):
        con.execute(
            "INSERT INTO batch_job (id, owner, kb, title, questions, instruction, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'running', ?)",
            (job_id, owner, kb, title, json.dumps([q.model_dump() for q in questions], ensure_ascii=False), instruction,
             _now()))
        for i, d in enumerate(docs):
            con.execute("INSERT INTO batch_item (job_id, position, doc, status) VALUES (?, ?, ?, 'pending')", (job_id, i, d))

    db.run(tx)
    return get(owner, job_id)


def list_for(owner: str) -> list[dict]:
    """The owner's jobs, newest first, with counts by item status. Blocking."""
    def tx(con):
        jobs = [_job(r) for r in con.execute(
            f"SELECT {', '.join(_JOB)} FROM batch_job WHERE owner = ? ORDER BY created_at DESC", (owner,)).fetchall()]
        for j in jobs:
            j["counts"] = dict(con.execute(
                "SELECT status, COUNT(*) FROM batch_item WHERE job_id = ? GROUP BY status", (j["id"],)).fetchall())
        return jobs
    return db.run(tx)


def get(owner: str, job_id: str) -> dict | None:
    """The owner's job with its items in order. Blocking."""
    def tx(con):
        row = con.execute(f"SELECT {', '.join(_JOB)} FROM batch_job WHERE id = ? AND owner = ?", (job_id, owner)).fetchone()
        if row is None:
            return None
        job = _job(row)
        job["items"] = [_item(r) for r in con.execute(
            f"SELECT {', '.join(_ITEM)} FROM batch_item WHERE job_id = ? ORDER BY position", (job_id,)).fetchall()]
        job["counts"] = {}
        for i in job["items"]:
            job["counts"][i["status"]] = job["counts"].get(i["status"], 0) + 1
        return job
    return db.run(tx)


def stop(owner: str, job_id: str) -> bool:
    """Stop after the document under way. Blocking."""
    return db.run(lambda con: con.execute(
        "UPDATE batch_job SET status = 'stopped', finished_at = ? WHERE id = ? AND owner = ? AND status = 'running'",
        (_now(), job_id, owner)).rowcount) > 0


def resume(owner: str, job_id: str) -> bool:
    """Continue: the documents still missing and those that failed; `wake`
    the runner after. Blocking."""
    def tx(con):
        if not con.execute("UPDATE batch_job SET status = 'running', finished_at = NULL WHERE id = ? AND owner = ?",
                           (job_id, owner)).rowcount:
            return False
        con.execute("UPDATE batch_item SET status = 'pending', error = NULL WHERE job_id = ? AND status = 'error'", (job_id,))
        return True
    return db.run(tx)


def delete(owner: str, job_id: str) -> bool:
    """Blocking."""
    def tx(con):
        if not con.execute("DELETE FROM batch_job WHERE id = ? AND owner = ?", (job_id, owner)).rowcount:
            return False
        con.execute("DELETE FROM batch_item WHERE job_id = ?", (job_id,))
        return True
    return db.run(tx)


def _next() -> tuple[dict, dict] | None:
    """The oldest running job's next document, or None. A running job with
    none left is finished. Blocking."""
    def tx(con):
        for row in con.execute(f"SELECT {', '.join(_JOB)} FROM batch_job WHERE status = 'running' ORDER BY created_at").fetchall():
            job = _job(row)
            item = con.execute(f"SELECT {', '.join(_ITEM)} FROM batch_item WHERE job_id = ? AND status = 'pending' "
                               "ORDER BY position LIMIT 1", (job["id"],)).fetchone()
            if item is None:
                con.execute("UPDATE batch_job SET status = 'done', finished_at = ?, current = NULL WHERE id = ?",
                            (_now(), job["id"]))
                continue
            item = _item(item)
            con.execute("UPDATE batch_job SET current = ?, current_started_at = ? WHERE id = ?",
                        (item["doc"], _now(), job["id"]))
            return job, item
        return None
    return db.run(tx)


def _record(job_id: str, position: int, status: str, a: analysis.Analysis | None, error: str | None,
            prompt_version: str = analysis.PROMPT_VERSION) -> None:
    row = (status, json.dumps(a.answers, ensure_ascii=False) if a and a.answers else None,
           a.tokens if a else None, a.parts if a else None, a.ms if a else None, error,
           json.dumps({"model": llm_settings.current().model, "prompt_version": prompt_version, "usage": a.usage,
                       **({"llm_io": a.llm_io} if a and a.llm_io else {})}, ensure_ascii=False) if a else None,
           _now(), job_id, position)
    def tx(con):
        con.execute("UPDATE batch_item SET status = ?, answers = ?, tokens = ?, parts = ?, ms = ?, error = ?, meta = ?,"
                    " finished_at = ? WHERE job_id = ? AND position = ?", row)
        # A job stopped while this document was read has none under way now.
        con.execute("UPDATE batch_job SET current = NULL WHERE id = ? AND status != 'running'", (job_id,))
    db.run(tx)


async def loop(os_client: AsyncOpenSearch) -> None:
    """The runner, started with the API: one document at a time across all
    running jobs, each with the LLM client in force (clients.llm), which an
    admin may have changed since the runner started."""
    global _wake
    _wake = asyncio.Event()
    while True:
        try:
            nxt = await asyncio.to_thread(_next)
        except Exception:
            # ⚠️ Logged, not raised: a database hiccup must not end the runner; it looks again shortly.
            logger.exception("batch runner: reading the queue failed")
            nxt = None
        if nxt is None:
            _wake.clear()
            try:
                await asyncio.wait_for(_wake.wait(), timeout=30)
            except TimeoutError:
                pass
            continue
        job, item = nxt
        llm = clients.llm
        try:
            if job["instruction"] is not None:
                a = await analysis.direct(llm, os_client, job["kb"], item["doc"], job["instruction"])
                version = analysis.DIRECT_PROMPT_VERSION
            else:
                questions = [Question(**q) for q in job["questions"]]
                a = await analysis.analyze(llm, os_client, job["kb"], item["doc"], questions)
                version = analysis.PROMPT_VERSION
            await asyncio.to_thread(_record, job["id"], item["position"], a.status, a, None, version)
        except Exception as exc:
            # The document fails, the job goes on; the message is kept for the person who runs it.
            logger.exception("batch job %s: %s failed", job["id"], item["doc"])
            await asyncio.to_thread(_record, job["id"], item["position"], "error", None,
                                    f"{type(exc).__name__}: {exc}"[:300])


_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _cell(value):
    """A cell Excel shows as text: one starting like a formula gets a leading
    quote (answers and quotes are document text), a plain number stays one."""
    if not isinstance(value, str) or not value.startswith(_FORMULA_START):
        return value
    try:
        float(value.replace(",", "."))
        return value
    except ValueError:
        return "'" + value


def export_csv(job: dict) -> str:
    """One row per document: its status, then per question the answer and its quote."""
    out = io.StringIO()
    w = csv.writer(out)
    header = ["document", "status"]
    for q in job["questions"]:
        header += [q["question"], f"{q['question']} (quote)"]
    w.writerow([_cell(c) for c in header])
    for i in job["items"]:
        row = [i["doc"], i["status"]]
        for a in i["answers"] or [{}] * len(job["questions"]):
            v = a.get("answer")
            row += ["" if v is None else ("yes" if v is True else "no" if v is False else v), a.get("quote", "")]
        w.writerow([_cell(c) for c in row])
    return out.getvalue()


def export_zip(job: dict) -> bytes:
    """A direct job's replies: one Markdown file per answered document, named
    after it (its position added where two documents share a name)."""
    out = io.BytesIO()
    used: set[str] = set()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for i in job["items"]:
            if i["status"] != "ok" or not i["answers"]:
                continue
            name = PurePosixPath(i["doc"].replace("\\", "/")).stem or "document"
            if f"{name}.md" in used:
                name = f"{name}-{i['position'] + 1}"
            used.add(f"{name}.md")
            z.writestr(f"{name}.md", i["answers"][0]["answer"] + "\n")
    return out.getvalue()


def question_sets(owner: str) -> list[dict]:
    """Blocking."""
    rows = db.run(lambda con: con.execute(
        "SELECT name, questions, instruction, updated_at FROM batch_question_set WHERE owner = ? ORDER BY name",
        (owner,)).fetchall())
    return [{"name": n, "questions": json.loads(q), "instruction": i, "updated_at": u} for n, q, i, u in rows]


def save_question_set(owner: str, name: str, questions: list[Question], instruction: str | None = None) -> None:
    """Questions, or (direct mode) an instruction. Blocking."""
    db.run(lambda con: con.execute(
        "INSERT INTO batch_question_set (owner, name, questions, instruction, updated_at) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT (owner, name) DO UPDATE SET questions = excluded.questions, instruction = excluded.instruction,"
        " updated_at = excluded.updated_at",
        (owner, name, json.dumps([q.model_dump() for q in questions], ensure_ascii=False), instruction, _now())))


def delete_question_set(owner: str, name: str) -> bool:
    """Blocking."""
    return db.run(lambda con: con.execute(
        "DELETE FROM batch_question_set WHERE owner = ? AND name = ?", (owner, name)).rowcount) > 0
