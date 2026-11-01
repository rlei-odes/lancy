"""HTTP API.

    uvicorn lancy.api:app --reload
"""

from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI
from haystack.utils import Secret
from haystack_integrations.components.rankers.jina import JinaRanker
from pydantic import BaseModel, Field

from lancy import search, stats
from lancy.config import settings
from lancy.embedding import query_embedder


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.os_client = search.client()
    app.state.embedder = query_embedder()
    s = settings()
    # vLLM serves without a key; the ranker still sends one.
    app.state.ranker = JinaRanker(model=s.rerank_model, api_key=Secret.from_token("unused"), base_url=s.rerank_url)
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


@app.post("/api/v1/retrieve")
async def retrieve(request: RetrieveRequest) -> RetrieveResponse:
    """Retrieval Probe: ranked passages for a query. Also feeds the eval harness."""
    embedding = (await app.state.embedder.run_async(text=request.query))["embedding"]
    retriever = search.HybridRetriever(
        app.state.os_client, settings().index, request.search_pipeline or settings().search_pipeline
    )
    candidates = max(request.top_k, settings().rerank_candidates) if request.rerank else request.top_k
    documents = (
        await retriever.run_async(
            query=request.query,
            query_embedding=embedding,
            kb=request.kb,
            top_k=candidates,
            title_boost=settings().title_boost if request.title_boost is None else request.title_boost,
        )
    )["documents"]
    if request.rerank and documents:
        documents = (await app.state.ranker.run_async(query=request.query, documents=documents, top_k=request.top_k))[
            "documents"
        ]
    return RetrieveResponse(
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
