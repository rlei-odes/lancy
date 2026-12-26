"""The DMS intake (lancy.intake): pushing document versions, their jobs and
states; and the internal endpoints the ingest worker (lancy.worker) claims
jobs and reports through."""

import asyncio
import base64
import json
import logging
import secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, Form, Header, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel

from lancy import auth, clients, events, intake, kbs, originals, parsing, search, stats, tokens
from lancy.config import settings
from lancy.deps import intake_caller, intake_kb, query_filter
from lancy.filters import clauses, matches, missing
from lancy.parsing import SUFFIXES

router = APIRouter()
logger = logging.getLogger(__name__)


_VERSION_PATH = "/api/v1/kbs/{kb}/documents/{doc_id}/revisions/{revision}/versions/{version}"


class PushResponse(BaseModel):
    # None when this version is indexed already with the same file content.
    job_id: str | None
    # The file is the version's already: nothing is indexed again.
    unchanged: bool
    # The metadata differed from the version's and replaced it (on the
    # chunks at once when indexed; a waiting job takes it).
    metadata_updated: bool = False
    # Other documents' versions with the same file ("doc_id/revision/version"):
    # indexed anyway; search shows their passages once.
    same_file_as: list[str] = []
    # The same file as the version's, whose `source_ref` this push recorded.
    source_ref_recorded: bool = False


@router.put(_VERSION_PATH, status_code=202)
async def push_document(
    kb: str,
    doc_id: str,
    revision: str,
    version: str,
    response: Response,
    file: UploadFile,
    metadata: str = Form("{}", description="JSON: the fixed fields (lancy.intake.FIXED_FIELDS), `related`, anything else"),
    delete_previous: bool = Form(False, description="delete the document's other versions once this one is indexed"),
    source_ref: str | None = Form(None, description="the DMS's own reference of exactly this file, the one its "
                                                    "download takes; in a KB with a document source, Lancy keeps "
                                                    "the file only until it is indexed"),
    user: auth.User = Depends(intake_caller("documents:write")),
) -> PushResponse:
    """Push one document version (the PDF, or an email with its attachments;
    lancy.parsing.SUFFIXES lists the formats accepted).
    Queues a job for the ingest worker; GET /api/v1/jobs/{job_id} follows it.
    The same file again queues nothing; with other metadata, the metadata
    replaces the version's without parsing. The KB's service token, or an
    admin session. Metadata the KB requires (its filters marked required)
    must be present, or the push is refused. In a KB with a document source
    (docs/adr/0003-originals-from-the-dms.md), a push with `source_ref`, the
    DMS's reference of exactly this file, has its file kept only until it is
    indexed (then as long as it stays in the originals cache), and fetched
    by the reference when it is needed again; a push without one (a file
    from outside the DMS) keeps its file."""
    await intake_kb(user, kb)
    if not await asyncio.to_thread(kbs.exists, kb):
        raise HTTPException(status_code=404, detail="no such KB")
    source = await asyncio.to_thread(kbs.document_source, kb)
    try:
        if source_ref is not None:
            configured = originals.sources().get(source or "")
            if configured is not None:
                configured.check_ref(source_ref)
            else:
                originals.check_ref(source_ref)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    filename = file.filename or "document"
    if Path(filename).suffix.lower() not in SUFFIXES:
        raise HTTPException(status_code=415,
                            detail=f"unsupported file type; one of {', '.join(sorted(SUFFIXES))}")
    try:
        intake.check_version(doc_id, revision, version, filename)
        meta = json.loads(metadata)
        if not isinstance(meta, dict):
            raise ValueError("metadata must be a JSON object")
        intake.split_metadata(meta)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if absent := missing(meta, await asyncio.to_thread(kbs.kb_filters, kb)):
        raise HTTPException(status_code=422, detail=f"missing required metadata: {', '.join(absent)}")
    if file.size is not None and file.size > settings().max_upload_mb * 2**20:
        raise HTTPException(status_code=413, detail=f"file larger than {settings().max_upload_mb} MB")
    pushed = await asyncio.to_thread(
        intake.push, kb, doc_id, revision, version, filename, file.file, meta, delete_previous, source_ref
    )
    if pushed.source_ref_recorded:
        await asyncio.to_thread(intake.release_stored, kb, doc_id, revision, version)
    if pushed.same_file_as and pushed.job_id is not None:
        # Indexed anyway, so each document keeps its own name and metadata; search shows the passages once.
        await asyncio.to_thread(_log_ingest, {"kb": kb, "doc_id": doc_id, "revision": revision, "version": version},
                                "duplicate_file", filename=filename, same_file_as=pushed.same_file_as)
    if pushed.job_id is None:
        response.status_code = 200
        if pushed.metadata_changed:
            chunks = await intake.update_metadata(clients.os_client, kb, doc_id, revision, version, meta)
            await asyncio.to_thread(_log_ingest, {"kb": kb, "doc_id": doc_id, "revision": revision,
                                                  "version": version}, "metadata_updated", chunks=chunks)
    return PushResponse(job_id=pushed.job_id, unchanged=pushed.job_id is None,
                        metadata_updated=pushed.metadata_changed, same_file_as=pushed.same_file_as,
                        source_ref_recorded=pushed.source_ref_recorded)


@router.get("/api/v1/jobs/{job_id}")
async def intake_job(job_id: str, user: auth.User = Depends(intake_caller("documents:read"))) -> dict:
    """State of an intake job: queued (with `queued_ahead`, the jobs before
    it), running (with its step and, while a PDF is parsed, `pages_done` of
    `pages_total`), done, failed, cancelled."""
    job = await asyncio.to_thread(intake.get_job, job_id)
    if job is None or (user.token is not None and job["kb"] not in await asyncio.to_thread(tokens.kbs_of, user.token)):
        raise HTTPException(status_code=404, detail="no intake job with this ID")
    if job["state"] == "queued":
        job["queued_ahead"] = await asyncio.to_thread(intake.queued_ahead, job)
    return job


@router.post("/api/v1/jobs/{job_id}/cancel")
async def cancel_intake_job(job_id: str, user: auth.User = Depends(intake_caller("documents:write"))) -> dict:
    """Cancel a queued job at once, a running one within seconds."""
    await intake_job(job_id, user)
    job = await asyncio.to_thread(intake.cancel_job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no intake job with this ID")
    if job["state"] == "cancelled":  # a running job is logged when the worker stops it
        await asyncio.to_thread(lambda: _log_ingest(job, "cancelled", **_job_detail(job)))
    return job


def _since(value: str | None) -> str | None:
    """An ISO 8601 time as stored (UTC, milliseconds); one without a zone is UTC."""
    if value is None:
        return None
    try:
        t = datetime.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="since: not an ISO 8601 time") from exc
    return (t if t.tzinfo else t.replace(tzinfo=UTC)).astimezone(UTC).isoformat(timespec="milliseconds")


@router.get("/api/v1/kbs/{kb}/documents")
async def kb_documents(
    kb: str,
    response: Response,
    doc_id: str | None = None,
    status: str | None = Query(None, description="comma-separated: pending, indexed, failed, invalid, deleted"),
    current: bool | None = Query(None, description="true: only each document's current version; false: all others"),
    stale: bool | None = Query(None, description="true: only versions indexed under another ingest profile than "
                                                 "the current one; false: only those under the current one"),
    since: str | None = Query(None, description="ISO 8601: only versions changed after it"),
    sort: Literal["doc_id", "updated"] = Query("doc_id", description="doc_id: by document, revision, version; "
                                                                     "updated: oldest change first"),
    limit: int | None = Query(None, ge=1, le=1000, description="at most this many; the next page's cursor in "
                                                              "the X-Next-Cursor header"),
    cursor: str | None = Query(None, description="X-Next-Cursor of the previous page"),
    filters: str | None = Query(None, description="JSON: the metadata filter"),
    user: auth.User = Depends(intake_caller("documents:read")),
) -> list[dict]:
    """The pushed versions of the KB's documents, tombstones included, with
    status, current flag, content hash, dates (`updated_at`: the last change
    of any kind), metadata as pushed, links and quality checks: what the
    pushing side reconciles against and polls. `stale`: an indexed (or
    invalid) version indexed under another ingest profile than the current
    one (an earlier parser, chunker or embedder; `POST /kbs/{kb}/reindex`).
    Narrowed by document, status, current, stale, a change after `since`, or
    a metadata filter (a queued or failed version by its pushed metadata; not
    deleted ones); paged with
    `limit` and `cursor`."""
    await intake_kb(user, kb)
    statuses = [s.strip() for s in status.split(",") if s.strip()] if status else None
    if statuses and (unknown := set(statuses) - set(intake.STATUSES)):
        raise HTTPException(status_code=422, detail=f"status: unknown {', '.join(sorted(unknown))}")
    metadata = await query_filter(kb, filters)
    versions = await asyncio.to_thread(intake.list_versions, kb, doc_id, statuses, current, _since(since))
    if metadata:
        indexed, _ = await stats.indexed_documents(clients.os_client, settings().index, kb, clauses(metadata))
        docs = {d["doc"] for d in indexed}
        # A queued or failed version is not in the index: by the metadata it was pushed with.
        versions = [v for v in versions if v["doc"] in docs
                    or (v["status"] in ("pending", "failed") and matches(v["metadata"], metadata))]
    current_profile = parsing.profile_id(parsing.profile())
    for v in versions:
        v["stale"] = v["status"] in ("indexed", "invalid") and v["profile_id"] != current_profile
    if stale is not None:
        versions = [v for v in versions if v["stale"] == stale]
    try:
        shown, following = intake.page(versions, sort, cursor, limit)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"cursor: {exc}") from exc
    if following:
        response.headers["X-Next-Cursor"] = following
    return shown


class ReindexRequest(BaseModel):
    # false: the stale and failed versions; true: every version that is not
    # deleted (a full re-index).
    everything: bool = False


@router.post("/api/v1/kbs/{kb}/reindex", status_code=202)
async def reindex(kb: str, request: ReindexRequest, user: auth.User = Depends(intake_caller("documents:write"))) -> dict:
    """Index the KB's pushed versions again from their stored files and
    metadata: those indexed under another ingest profile (after a parser,
    chunker or embedder change) and those that failed, or with `everything`
    all of them. One job per version, in the queue after what is waiting
    already; a version stays searchable as it was until its job replaces its
    chunks. Returns how many were queued."""
    await intake_kb(user, kb)
    if not await asyncio.to_thread(kbs.exists, kb):
        raise HTTPException(status_code=404, detail="no such KB")
    queued = await asyncio.to_thread(intake.queue_reindex, kb, parsing.profile_id(parsing.profile()), request.everything)
    await asyncio.to_thread(lambda: events.record("ingest", "reindex_queued", user_id=user.id,
                                                  username=user.username, kb=kb,
                                                  detail={"versions": queued, "everything": request.everything}))
    return {"queued": queued}


@router.get("/api/v1/kbs/{kb}/indexed")
async def kb_indexed_documents(
    kb: str,
    response: Response,
    filters: str | None = Query(None, description="JSON: the metadata filter"),
    limit: int | None = Query(None, ge=1, le=10000, description="at most this many; the next page's cursor in "
                                                               "the X-Next-Cursor header"),
    cursor: str | None = Query(None, description="X-Next-Cursor of the previous page"),
    user: auth.User = Depends(intake_caller("documents:read")),
) -> list[dict]:
    """The KB's documents as the search index holds them, by `doc`, each with
    its chunk count: also those loaded by the corpus ingest, which have no
    intake record. All of them, or paged with `limit` and `cursor`."""
    await intake_kb(user, kb)
    if not await asyncio.to_thread(kbs.exists, kb):
        raise HTTPException(status_code=404, detail="no such KB")
    metadata = await query_filter(kb, filters)
    try:
        after = base64.urlsafe_b64decode(cursor.encode()).decode() if cursor else None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="cursor: not a cursor of this list") from exc
    docs, following = await stats.indexed_documents(clients.os_client, settings().index, kb, clauses(metadata),
                                                    limit, after)
    if following is not None:
        response.headers["X-Next-Cursor"] = base64.urlsafe_b64encode(following.encode()).decode()
    return docs


@router.get("/api/v1/kbs/{kb}/documents/{doc_id}/related")
async def related_documents(kb: str, doc_id: str, user: auth.User = Depends(intake_caller("documents:read"))) -> list[str]:
    """Documents linked to this one, in either direction."""
    await intake_kb(user, kb)
    return await asyncio.to_thread(intake.related_to, kb, doc_id)


class StatusRequest(BaseModel):
    invalid: bool


@router.patch(_VERSION_PATH)
async def set_version_status(
    kb: str, doc_id: str, revision: str, version: str, request: StatusRequest,
    user: auth.User = Depends(intake_caller("documents:write")),
) -> dict:
    """Set a version invalid (kept, never searched by default) or valid again."""
    await intake_kb(user, kb)
    v = await asyncio.to_thread(intake.get_version, kb, doc_id, revision, version)
    if v is None or v["status"] not in ("indexed", "invalid"):
        raise HTTPException(status_code=409, detail="only an indexed version can be set invalid or valid")
    await asyncio.to_thread(intake.set_invalid, kb, doc_id, revision, version, request.invalid)
    await intake.refresh(clients.os_client, kb, doc_id)
    await asyncio.to_thread(_log_ingest, v, "invalid" if request.invalid else "valid")
    return await asyncio.to_thread(intake.get_version, kb, doc_id, revision, version)


@router.delete(_VERSION_PATH)
async def delete_version(
    kb: str, doc_id: str, revision: str, version: str, user: auth.User = Depends(intake_caller("documents:write"))
) -> dict:
    """Delete one version: chunks out of search, the record kept as a tombstone."""
    await intake_kb(user, kb)
    n = await intake.delete(clients.os_client, kb, doc_id, revision, version)
    if n == 0:
        raise HTTPException(status_code=404, detail="no such version, or deleted already")
    await asyncio.to_thread(_log_ingest, {"kb": kb, "doc_id": doc_id, "revision": revision, "version": version},
                            "deleted")
    return {"deleted_versions": n}


@router.delete("/api/v1/kbs/{kb}/documents/{doc_id}")
async def delete_document(kb: str, doc_id: str, user: auth.User = Depends(intake_caller("documents:write"))) -> dict:
    """Delete every version of a document; the records stay as tombstones."""
    await intake_kb(user, kb)
    n = await intake.delete(clients.os_client, kb, doc_id)
    if n == 0:
        raise HTTPException(status_code=404, detail="no such document, or deleted already")
    await asyncio.to_thread(lambda: events.record("ingest", "deleted", kb=kb, subject=doc_id,
                                                  detail={"versions": n}))
    return {"deleted_versions": n}


def _log_ingest(job_or_version: dict, outcome: str, **detail) -> None:
    """One ingest event for a document version (a job or a version record). Blocking."""
    j = job_or_version
    events.record("ingest", outcome, kb=j["kb"], subject=f"{j['doc_id']}/{j['revision']}/{j['version']}",
                  detail={k: v for k, v in detail.items() if v is not None})


def _job_detail(job: dict) -> dict:
    """File name and size of the job's version, and how long the job ran."""
    v = intake.get_version(job["kb"], job["doc_id"], job["revision"], job["version"])
    path = intake.file_path(job["kb"], job["doc_id"], job["revision"], job["version"], v["filename"]) if v else None
    ms = None
    if job.get("started_at"):
        ms = round((datetime.now(UTC) - datetime.fromisoformat(job["started_at"])).total_seconds() * 1000)
    return {"filename": v["filename"] if v else None, "bytes": path.stat().st_size if path and path.exists() else None,
            "duration_ms": ms}


# ── Internal: the ingest worker (lancy.worker) ───────────────────────────────
# The API is the only process on the app database (Turso locks the file per
# process); the worker claims jobs and reports their end here.


def _worker_token(authorization: str = Header("")) -> None:
    token = settings().worker_token
    if token is None:
        raise HTTPException(status_code=503, detail="internal endpoints disabled: WORKER_TOKEN is not set")
    if not secrets.compare_digest(authorization, f"Bearer {token.get_secret_value()}"):
        raise HTTPException(status_code=401, detail="invalid worker token")
    intake.worker_seen()


_internal = [Depends(_worker_token)]


@router.post("/api/v1/internal/jobs/claim", dependencies=_internal)
async def claim_job(response: Response) -> dict | None:
    """The oldest queued job, now running, with its version (file name and
    metadata as pushed) and the KB's document source (where the original is
    fetched from when it is not kept); 204 when the queue is empty or the
    ingest is stopped."""
    job = await asyncio.to_thread(intake.claim_job)
    if job is None:
        response.status_code = 204
        return None
    v = await asyncio.to_thread(intake.get_version, job["kb"], job["doc_id"], job["revision"], job["version"])
    return {"job": job, "version": v, "document_source": await asyncio.to_thread(kbs.document_source, job["kb"])}


INTERRUPTED = "interrupted: the ingest worker stopped during the job"


@router.post("/api/v1/internal/jobs/interrupted", dependencies=_internal)
async def interrupted_jobs() -> dict:
    """Called by the worker as it starts: one worker takes jobs, so a job
    still running then was cut off when the worker stopped (a restart, an
    out-of-memory kill). Each is failed, its chunks removed, so that the
    version can be pushed again; not queued again, as a document that kills
    the worker would kill it on every start."""
    jobs = await asyncio.to_thread(intake.running_jobs)
    for job in jobs:
        await intake.fail_job(clients.os_client, job, INTERRUPTED, False)
        await asyncio.to_thread(lambda job=job: _log_ingest(job, "failed", error=INTERRUPTED, **_job_detail(job)))
    return {"failed": len(jobs)}


class StepRequest(BaseModel):
    step: str
    # While a PDF is parsed: its pages read, and in all.
    pages: tuple[int, int] | None = None


@router.post("/api/v1/internal/jobs/{job_id}/step", dependencies=_internal)
async def job_step(job_id: str, request: StepRequest) -> dict:
    """Record the running job's step and progress; `cancel` true when a
    cancel was requested, `stop` when the ingest was stopped."""
    go_on = await asyncio.to_thread(intake.job_step, job_id, request.step, request.pages)
    return {"cancel": not go_on, "stop": await asyncio.to_thread(intake.stopped) is not None}


async def _running_job(job_id: str) -> dict:
    job = await asyncio.to_thread(intake.get_job, job_id)
    if job is None or job["state"] != "running":
        raise HTTPException(status_code=409, detail="no running job with this ID")
    return job


class IndexedRequest(BaseModel):
    chunks: int
    related: list[str]
    # The ingest quality checks (lancy.quality).
    checks: dict | None = None
    # The ingest profile the worker indexed under (lancy.parsing.profile).
    profile: dict | None = None


@router.post("/api/v1/internal/jobs/{job_id}/indexed", dependencies=_internal)
async def job_indexed(job_id: str, request: IndexedRequest) -> dict:
    """The worker has written the version's chunks: decide the current version,
    delete the other versions if the push asked for it, finish the job."""
    job = await _running_job(job_id)
    detail = await asyncio.to_thread(_job_detail, job)  # before the pushed file moves into the originals cache
    current = await intake.complete_job(clients.os_client, job, request.chunks, request.related, request.checks,
                                        request.profile)
    warnings = (request.checks or {}).get("warnings") or None
    await asyncio.to_thread(lambda: _log_ingest(job, "indexed", chunks=request.chunks, warnings=warnings,
                                                reindex=job["reason"] == "reindex" or None, **detail))
    return {"current": {"revision": current["revision"], "version": current["version"]} if current else None}


@router.post("/api/v1/internal/jobs/{job_id}/requeue", dependencies=_internal)
async def job_requeued(job_id: str) -> dict:
    """The worker gave the job up because the ingest was stopped, nothing
    written: back in the queue, or cancelled when that was requested or its
    version deleted meanwhile."""
    job = await _running_job(job_id)
    state = await asyncio.to_thread(intake.requeue_job, job_id)
    if state == "running":
        return await job_failed(job_id, FailedRequest(error="cancelled", cancelled=True))
    logger.info("job %s of %s: back in the queue", job_id, job["doc_id"])
    return {"state": state}


class FailedRequest(BaseModel):
    error: str
    cancelled: bool = False


@router.post("/api/v1/internal/jobs/{job_id}/failed", dependencies=_internal)
async def job_failed(job_id: str, request: FailedRequest) -> dict:
    """The job did not finish: its chunks removed, the error recorded."""
    job = await _running_job(job_id)
    await intake.fail_job(clients.os_client, job, request.error, request.cancelled)
    await asyncio.to_thread(lambda: _log_ingest(
        job, "cancelled" if request.cancelled else "failed",
        error=None if request.cancelled else request.error[:1000], **_job_detail(job)))
    return {"state": "cancelled" if request.cancelled else "failed"}
