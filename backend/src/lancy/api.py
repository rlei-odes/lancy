"""HTTP API.

    uvicorn lancy.api:app --reload
"""

import time
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI
from haystack import Document
from pydantic import BaseModel, Field

from lancy import answer, ranking, search, stats
from lancy.config import settings
from lancy.embedding import query_embedder


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.os_client = search.client()
    app.state.embedder = query_embedder()
    app.state.ranker = ranking.ranker()
    app.state.llm = answer.generator()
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


class Passage(BaseModel):
    id: str
    doc: str
    attachment: str | None
    page_start: int | None
    page_end: int | None
    headings: list[str]
    score: float
    text: str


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
    status: Literal["answered", "partial", "insufficient_evidence"]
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
    return AnswerResponse(
        status=result.status,
        claims=[
            ClaimOut(text=c.text, citations=[CitationOut(**vars(x)) for x in c.citations]) for c in result.claims
        ],
        missing=result.missing,
        sources=[Source(handle=h, **_passage(d).model_dump()) for h, d in result.sources.items()],
        model=s.llm_model,
        prompt_version=answer.PROMPT_VERSION,
        timings_ms=timings,
        usage={k: v for k, v in result.usage.items() if isinstance(v, int)},
    )


@app.get("/api/v1/kbs/{kb}/stats")
async def kb_stats(kb: str) -> stats.KbStats:
    """Chunk counts and size distribution of a knowledge base."""
    return await stats.kb_stats(app.state.os_client, settings().index, kb)
