"""HTTP API.

    uvicorn lancy.api:app --reload
"""

import time
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel, Field

from lancy import ranking, search, stats
from lancy.config import settings
from lancy.embedding import query_embedder


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.os_client = search.client()
    app.state.embedder = query_embedder()
    app.state.ranker = ranking.ranker()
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


@app.post("/api/v1/retrieve")
async def retrieve(request: RetrieveRequest) -> RetrieveResponse:
    """Retrieval Probe: ranked passages for a query. Also feeds the eval harness."""
    s = settings()
    t0 = time.perf_counter()
    embedding = (await app.state.embedder.run_async(text=request.query))["embedding"]
    t1 = time.perf_counter()
    retriever = search.HybridRetriever(app.state.os_client, s.index, request.search_pipeline or s.search_pipeline)
    pool = request.rerank_candidates or s.rerank_candidates
    candidates = max(request.top_k, pool) if request.rerank else request.top_k
    documents = (
        await retriever.run_async(
            query=request.query,
            query_embedding=embedding,
            kb=request.kb,
            top_k=candidates,
            title_boost=s.title_boost if request.title_boost is None else request.title_boost,
        )
    )["documents"]
    t2 = time.perf_counter()
    if request.rerank and documents:
        documents = (await app.state.ranker.run_async(query=request.query, documents=documents, top_k=request.top_k))[
            "documents"
        ]
    t3 = time.perf_counter()
    return RetrieveResponse(
        timings_ms={
            "embed": round((t1 - t0) * 1000, 1),
            "search": round((t2 - t1) * 1000, 1),
            "rerank": round((t3 - t2) * 1000, 1),
        },
        passages=[
            Passage(
                id=d.id,
                doc=d.meta["doc"],
                attachment=d.meta.get("attachment"),
                page_start=d.meta.get("page_start"),
                page_end=d.meta.get("page_end"),
                headings=d.meta.get("headings") or [],
                score=d.score,
                text=d.content,
            )
            for d in documents
        ]
    )


@app.get("/api/v1/kbs/{kb}/stats")
async def kb_stats(kb: str) -> stats.KbStats:
    """Chunk counts and size distribution of a knowledge base."""
    return await stats.kb_stats(app.state.os_client, settings().index, kb)
