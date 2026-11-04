"""HTTP API.

    uvicorn lancy.api:app --reload
"""

import time
from contextlib import asynccontextmanager
from typing import Literal

import asyncio
import json
import secrets

from fastapi import Depends, FastAPI, Form, Header, HTTPException, Response, UploadFile
from haystack import Document
from pydantic import BaseModel, Field

from lancy import answer, db, intake, ranking, records, search, stats
from lancy.config import settings
from lancy.embedding import query_embedder


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.os_client = search.client()
    app.state.embedder = query_embedder()
    app.state.ranker = ranking.ranker()
    app.state.llm = answer.generator()
    await db.init()
    await search.ensure_mapping(app.state.os_client)
    try:
        yield
    finally:
        await app.state.os_client.close()


app = FastAPI(title="Lancy", lifespan=lifespan)


class RetrieveRequest(BaseModel):
    query: str = Field(min_length=1)
    kb: str
    top_k: int = Field(default=20, ge=1, le=200)
    # Defaults to the configured pipeline; the alternative exists for the eval.
    search_pipeline: Literal["lancy-rrf", "lancy-minmax"] | None = None
    # Defaults to the configured boost; the alternative exists for the eval.
    title_boost: float | None = Field(default=None, ge=0)
    # Cross-encoder over the hybrid candidates.
    rerank: bool = False
    # Defaults to the configured number; the alternative exists for the eval.
    rerank_candidates: int | None = Field(default=None, ge=1, le=500)
    # Also search superseded and invalid versions of pushed documents.
    include_superseded: bool = False


class Passage(BaseModel):
    id: str
    doc: str
    attachment: str | None
    page_start: int | None
    page_end: int | None
    headings: list[str]
    score: float
    text: str
    # Pushed documents only (lancy.intake): the DMS identity of the version,
    # and whether it is superseded or invalid (shown only when asked for).
    doc_id: str | None = None
    revision: str | None = None
    version: str | None = None
    superseded: bool = False
    invalid: bool = False


class RetrieveResponse(BaseModel):
    passages: list[Passage]
    # Wall time per step: embed, search, rerank (0 without reranking).
    timings_ms: dict[str, float]


async def _retrieve(
    query: str,
    kb: str,
    top_k: int,
    rerank: bool,
    search_pipeline: str | None = None,
    title_boost: float | None = None,
    rerank_candidates: int | None = None,
    include_superseded: bool = False,
) -> tuple[list[Document], dict[str, float]]:
    """Hybrid search, then the cross-encoder if `rerank`; returns the passages
    and the wall time per step (embed, search, rerank) in ms."""
    s = settings()
    t0 = time.perf_counter()
    embedding = (await app.state.embedder.run_async(text=query))["embedding"]
    t1 = time.perf_counter()
    retriever = search.HybridRetriever(app.state.os_client, s.index, search_pipeline or s.search_pipeline)
    pool = rerank_candidates or s.rerank_candidates
    documents = (
        await retriever.run_async(
            query=query,
            query_embedding=embedding,
            kb=kb,
            top_k=max(top_k, pool) if rerank else top_k,
            title_boost=s.title_boost if title_boost is None else title_boost,
            include_superseded=include_superseded,
        )
    )["documents"]
    t2 = time.perf_counter()
    if rerank and documents:
        documents = (await app.state.ranker.run_async(query=query, documents=documents, top_k=top_k))["documents"]
    t3 = time.perf_counter()
    timings = {"embed": t1 - t0, "search": t2 - t1, "rerank": t3 - t2}
    return documents, {k: round(v * 1000, 1) for k, v in timings.items()}


def _passage(d: Document) -> Passage:
    return Passage(
        id=d.id,
        doc=d.meta["doc"],
        attachment=d.meta.get("attachment"),
        page_start=d.meta.get("page_start"),
        page_end=d.meta.get("page_end"),
        headings=d.meta.get("headings") or [],
        score=d.score,
        text=d.content,
        doc_id=d.meta.get("doc_id"),
        revision=d.meta.get("revision"),
        version=d.meta.get("version"),
        superseded=bool(d.meta.get("superseded")),
        invalid=bool(d.meta.get("invalid")),
    )


@app.post("/api/v1/retrieve")
async def retrieve(request: RetrieveRequest) -> RetrieveResponse:
    """Retrieval Probe: ranked passages for a query. Also feeds the eval harness."""
    documents, timings = await _retrieve(
        request.query,
        request.kb,
        request.top_k,
        request.rerank,
        request.search_pipeline,
        request.title_boost,
        request.rerank_candidates,
        request.include_superseded,
    )
    return RetrieveResponse(timings_ms=timings, passages=[_passage(d) for d in documents])


class AnswerRequest(BaseModel):
    question: str = Field(min_length=1)
    kb: str


class Source(Passage):
    handle: str


class CitationOut(BaseModel):
    source: str  # handle of a source in `sources`
    quote: str
    # The quote's letters and digits occur in the cited passage, in order
    # (see lancy.answer.quote_found).
    quote_found: bool


class ClaimOut(BaseModel):
    text: str
    citations: list[CitationOut]


class AnswerResponse(BaseModel):
    # ID of the answer record (`GET /api/v1/answers/{id}`).
    answer_id: str
    status: Literal["answered", "partial", "insufficient_evidence"]
    # ISO 639-1 code of the question; the claims are written in it.
    language: str
    claims: list[ClaimOut]
    missing: str
    # Every passage the model was shown, by handle, in rank order.
    sources: list[Source]
    model: str
    prompt_version: str
    # Wall time per step: embed, search, rerank, generate.
    timings_ms: dict[str, float]
    usage: dict[str, int]


@app.post("/api/v1/answer")
async def answer_question(request: AnswerRequest) -> AnswerResponse:
    """Answer a question from the KB: retrieve and rerank, then the LLM writes
    claims, each cited by source handle and verbatim quote."""
    s = settings()
    documents, timings = await _retrieve(request.question, request.kb, s.answer_passages, rerank=True)
    t0 = time.perf_counter()
    result = await answer.answer(app.state.llm, request.question, documents)
    timings["generate"] = round((time.perf_counter() - t0) * 1000, 1)
    usage = {k: v for k, v in result.usage.items() if isinstance(v, int)}
    answer_id = await records.write(
        request.kb, request.question, result, s.llm_model, answer.PROMPT_VERSION, timings, usage
    )
    return AnswerResponse(
        answer_id=answer_id,
        status=result.status,
        language=result.language,
        claims=[
            ClaimOut(text=c.text, citations=[CitationOut(**vars(x)) for x in c.citations]) for c in result.claims
        ],
        missing=result.missing,
        sources=[Source(handle=h, **_passage(d).model_dump()) for h, d in result.sources.items()],
        model=s.llm_model,
        prompt_version=answer.PROMPT_VERSION,
        timings_ms=timings,
        usage=usage,
    )


@app.get("/api/v1/answers/{answer_id}")
async def answer_record(answer_id: str) -> dict:
    """The stored record of an answer: question, claims, every passage shown, model, prompt version, timings."""
    record = await records.get(answer_id)
    if record is None:
        raise HTTPException(status_code=404, detail="no answer record with this ID")
    return record


# ── DMS intake (lancy.intake) ────────────────────────────────────────────────

_VERSION_PATH = "/api/v1/kbs/{kb}/documents/{doc_id}/revisions/{revision}/versions/{version}"


class PushResponse(BaseModel):
    # None when this version is indexed already with the same file content.
    job_id: str | None
    unchanged: bool


@app.put(_VERSION_PATH, status_code=202)
async def push_document(
    kb: str,
    doc_id: str,
    revision: str,
    version: str,
    response: Response,
    file: UploadFile,
    metadata: str = Form("{}", description="JSON: the fixed fields (lancy.intake.FIXED_FIELDS), `related`, anything else"),
    delete_previous: bool = Form(False, description="delete the document's other versions once this one is indexed"),
) -> PushResponse:
    """Push one document version (the PDF, or an email with its attachments).
    Queues a job for the ingest worker; GET /api/v1/jobs/{job_id} follows it."""
    try:
        meta = json.loads(metadata)
        if not isinstance(meta, dict):
            raise ValueError("metadata must be a JSON object")
        intake.split_metadata(meta)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    data = await file.read()
    job_id = await asyncio.to_thread(
        intake.push, kb, doc_id, revision, version, file.filename or "document", data, meta, delete_previous
    )
    if job_id is None:
        response.status_code = 200
    return PushResponse(job_id=job_id, unchanged=job_id is None)


@app.get("/api/v1/jobs/{job_id}")
async def intake_job(job_id: str) -> dict:
    """State of an intake job: queued, running (with its step), done, failed, cancelled."""
    job = await asyncio.to_thread(intake.get_job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no intake job with this ID")
    return job


@app.post("/api/v1/jobs/{job_id}/cancel")
async def cancel_intake_job(job_id: str) -> dict:
    """Cancel a queued job at once, a running one at its next step."""
    job = await asyncio.to_thread(intake.cancel_job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no intake job with this ID")
    return job


@app.get("/api/v1/kbs/{kb}/documents")
async def kb_documents(kb: str, doc_id: str | None = None) -> list[dict]:
    """Every pushed version of the KB's documents, tombstones included, with
    status, current flag, content hash, dates, metadata as pushed and links:
    what the pushing side reconciles against."""
    return await asyncio.to_thread(intake.list_versions, kb, doc_id)


@app.get("/api/v1/kbs/{kb}/documents/{doc_id}/related")
async def related_documents(kb: str, doc_id: str) -> list[str]:
    """Documents linked to this one, in either direction."""
    return await asyncio.to_thread(intake.related_to, kb, doc_id)


class StatusRequest(BaseModel):
    invalid: bool


@app.patch(_VERSION_PATH)
async def set_version_status(kb: str, doc_id: str, revision: str, version: str, request: StatusRequest) -> dict:
    """Set a version invalid (kept, never searched by default) or valid again."""
    v = await asyncio.to_thread(intake.get_version, kb, doc_id, revision, version)
    if v is None or v["status"] not in ("indexed", "invalid"):
        raise HTTPException(status_code=409, detail="only an indexed version can be set invalid or valid")
    await asyncio.to_thread(intake.set_invalid, kb, doc_id, revision, version, request.invalid)
    await intake.refresh(app.state.os_client, kb, doc_id)
    return await asyncio.to_thread(intake.get_version, kb, doc_id, revision, version)


@app.delete(_VERSION_PATH)
async def delete_version(kb: str, doc_id: str, revision: str, version: str) -> dict:
    """Delete one version: chunks out of search, the record kept as a tombstone."""
    n = await intake.delete(app.state.os_client, kb, doc_id, revision, version)
    if n == 0:
        raise HTTPException(status_code=404, detail="no such version, or deleted already")
    return {"deleted_versions": n}


@app.delete("/api/v1/kbs/{kb}/documents/{doc_id}")
async def delete_document(kb: str, doc_id: str) -> dict:
    """Delete every version of a document; the records stay as tombstones."""
    n = await intake.delete(app.state.os_client, kb, doc_id)
    if n == 0:
        raise HTTPException(status_code=404, detail="no such document, or deleted already")
    return {"deleted_versions": n}


# ── Internal: the ingest worker (lancy.worker) ───────────────────────────────
# The API is the only process on the app database (Turso locks the file per
# process); the worker claims jobs and reports their end here.


def _worker_token(authorization: str = Header("")) -> None:
    token = settings().worker_token
    if token is None:
        raise HTTPException(status_code=503, detail="internal endpoints disabled: WORKER_TOKEN is not set")
    if not secrets.compare_digest(authorization, f"Bearer {token.get_secret_value()}"):
        raise HTTPException(status_code=401, detail="invalid worker token")


_internal = [Depends(_worker_token)]


@app.post("/api/v1/internal/jobs/claim", dependencies=_internal)
async def claim_job(response: Response) -> dict | None:
    """The oldest queued job, now running, with its version (file name and
    metadata as pushed); 204 when the queue is empty."""
    job = await asyncio.to_thread(intake.claim_job)
    if job is None:
        response.status_code = 204
        return None
    v = await asyncio.to_thread(intake.get_version, job["kb"], job["doc_id"], job["revision"], job["version"])
    return {"job": job, "version": v}


class StepRequest(BaseModel):
    step: str


@app.post("/api/v1/internal/jobs/{job_id}/step", dependencies=_internal)
async def job_step(job_id: str, request: StepRequest) -> dict:
    """Record the running job's step; `cancel` true when a cancel was requested."""
    return {"cancel": not await asyncio.to_thread(intake.job_step, job_id, request.step)}


async def _running_job(job_id: str) -> dict:
    job = await asyncio.to_thread(intake.get_job, job_id)
    if job is None or job["state"] != "running":
        raise HTTPException(status_code=409, detail="no running job with this ID")
    return job


class IndexedRequest(BaseModel):
    chunks: int
    related: list[str]


@app.post("/api/v1/internal/jobs/{job_id}/indexed", dependencies=_internal)
async def job_indexed(job_id: str, request: IndexedRequest) -> dict:
    """The worker has written the version's chunks: decide the current version,
    delete the other versions if the push asked for it, finish the job."""
    job = await _running_job(job_id)
    current = await intake.complete_job(app.state.os_client, job, request.chunks, request.related)
    return {"current": {"revision": current["revision"], "version": current["version"]} if current else None}


class FailedRequest(BaseModel):
    error: str
    cancelled: bool = False


@app.post("/api/v1/internal/jobs/{job_id}/failed", dependencies=_internal)
async def job_failed(job_id: str, request: FailedRequest) -> dict:
    """The job did not finish: its chunks removed, the error recorded."""
    job = await _running_job(job_id)
    await intake.fail_job(app.state.os_client, job, request.error, request.cancelled)
    return {"state": "cancelled" if request.cancelled else "failed"}


@app.get("/api/v1/kbs/{kb}/stats")
async def kb_stats(kb: str) -> stats.KbStats:
    """Chunk counts and size distribution of a knowledge base."""
    return await stats.kb_stats(app.state.os_client, settings().index, kb)
