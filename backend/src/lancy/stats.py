"""Knowledge base statistics, computed on demand by OpenSearch aggregations."""

from math import ceil
from statistics import median
from typing import Any

from opensearchpy import AsyncOpenSearch
from pydantic import BaseModel

from lancy.config import settings

# Chunks below this many tokens are counted as short: a heading or a caption
# on its own, which ranks badly and says little. Counted, never dropped.
SHORT_CHUNK_TOKENS = 32
HISTOGRAM_INTERVAL = 64
PERCENTILES = [5, 25, 50, 75, 95, 99]
# Bounded so that the aggregation stays cheap on large KBs; a KB with more
# documents reports chunks per document over the first this many.
MAX_DOCUMENTS = 10_000
PAGE_DOCUMENTS = 1000  # documents per request to the index (indexed_documents)
LONGEST = 5
# Bars of the chunks-per-document histogram, at most.
PER_DOCUMENT_BARS = 30


class TokenStats(BaseModel):
    min: int
    max: int
    avg: float
    percentiles: dict[str, float]
    histogram: list[tuple[int, int]]  # (lower bound in tokens, chunks)


class ChunksPerDocument(BaseModel):
    min: int
    median: float
    max: int
    histogram: list[tuple[int, int]]  # (lower bound in chunks, documents)


def per_document_histogram(counts: list[int]) -> list[tuple[int, int]]:
    """Documents by their number of chunks, in at most PER_DOCUMENT_BARS
    bars of equal width from 1 chunk; empty bars included, so the gaps show."""
    width = max(1, ceil(max(counts) / PER_DOCUMENT_BARS))
    bars = [0] * ceil(max(counts) / width)
    for n in counts:
        bars[(n - 1) // width] += 1
    return [(1 + i * width, d) for i, d in enumerate(bars)]


class SizeFlags(BaseModel):
    short: int  # under SHORT_CHUNK_TOKENS
    over_chunk_limit: int  # over chunk_max_tokens
    over_rerank_budget: int  # would leave too little room for query and prompt in the reranker


class LongChunk(BaseModel):
    doc: str
    part: str
    chunk_index: int
    tokens: int


class KbStats(BaseModel):
    kb: str
    chunks: int
    documents: int
    tokens: TokenStats | None
    chunks_per_document: ChunksPerDocument | None
    flags: SizeFlags
    longest: list[LongChunk]


async def index_overview(os_client: AsyncOpenSearch, index: str) -> dict:
    """Chunks and documents per KB, and the index's size on disk."""
    body = {"size": 0, "aggs": {"kbs": {"terms": {"field": "kb", "size": 1000},
                                        "aggs": {"documents": {"cardinality": {"field": "doc"}}}}}}
    response = await os_client.search(index=index, body=body)
    size = (await os_client.indices.stats(index=index, metric="store"))["_all"]["primaries"]["store"]["size_in_bytes"]
    return {
        "bytes": size,
        "kbs": [{"kb": b["key"], "chunks": b["doc_count"], "documents": b["documents"]["value"]}
                for b in response["aggregations"]["kbs"]["buckets"]],
    }


async def indexed_documents(os_client: AsyncOpenSearch, index: str, kb: str, filters: list[dict] | None = None,
                            limit: int | None = None, after: str | None = None) -> tuple[list[dict], str | None]:
    """The KB's documents as the index holds them, under the metadata filter:
    each `doc` with its chunks, by name, after the `doc` named `after`. All of
    them, or `limit` and the `doc` to continue after (None at the end).
    Covers documents loaded by the corpus ingest, which the intake records do
    not list. Read in pages of a composite aggregation, so no number of
    documents is cut off."""
    found: list[dict] = []
    while True:
        size = min(PAGE_DOCUMENTS, limit - len(found)) if limit else PAGE_DOCUMENTS
        composite: dict[str, Any] = {"size": size, "sources": [{"doc": {"terms": {"field": "doc"}}}]}
        if after is not None:
            composite["after"] = {"doc": after}
        response = await os_client.search(index=index, body={
            "size": 0,
            "query": {"bool": {"filter": [{"term": {"kb": kb}}, *(filters or [])]}},
            "aggs": {"docs": {"composite": composite}},
        })
        buckets = response["aggregations"]["docs"]["buckets"]
        found += [{"doc": b["key"]["doc"], "chunks": b["doc_count"]} for b in buckets]
        if len(buckets) < size:
            return found, None
        after = buckets[-1]["key"]["doc"]
        if limit and len(found) >= limit:
            return found, after


async def kb_stats(os_client: AsyncOpenSearch, index: str, kb: str) -> KbStats:
    s = settings()
    rerank_budget = s.rerank_max_tokens - s.rerank_reserve_tokens
    body: dict[str, Any] = {
        "size": LONGEST,
        "track_total_hits": True,
        "_source": ["doc", "part", "chunk_index", "tokens"],
        "sort": [{"tokens": "desc"}],
        "query": {"bool": {"filter": [{"term": {"kb": kb}}]}},
        "aggs": {
            "documents": {"cardinality": {"field": "doc"}},
            "tokens": {"stats": {"field": "tokens"}},
            "percentiles": {"percentiles": {"field": "tokens", "percents": PERCENTILES}},
            "histogram": {"histogram": {"field": "tokens", "interval": HISTOGRAM_INTERVAL, "min_doc_count": 1}},
            "per_document": {"terms": {"field": "doc", "size": MAX_DOCUMENTS}},
            "short": {"filter": {"range": {"tokens": {"lt": SHORT_CHUNK_TOKENS}}}},
            "over_chunk_limit": {"filter": {"range": {"tokens": {"gt": s.chunk_max_tokens}}}},
            "over_rerank_budget": {"filter": {"range": {"tokens": {"gt": rerank_budget}}}},
        },
    }
    response = await os_client.search(index=index, body=body)
    aggs = response["aggregations"]
    chunks = response["hits"]["total"]["value"]

    tokens = None
    if chunks:
        t = aggs["tokens"]
        tokens = TokenStats(
            min=int(t["min"]),
            max=int(t["max"]),
            avg=round(t["avg"], 1),
            percentiles={k: round(v, 1) for k, v in aggs["percentiles"]["values"].items()},
            histogram=[(int(b["key"]), b["doc_count"]) for b in aggs["histogram"]["buckets"]],
        )
    per_doc = [b["doc_count"] for b in aggs["per_document"]["buckets"]]
    return KbStats(
        kb=kb,
        chunks=chunks,
        documents=aggs["documents"]["value"],
        tokens=tokens,
        chunks_per_document=ChunksPerDocument(min=min(per_doc), median=median(per_doc), max=max(per_doc),
                                              histogram=per_document_histogram(per_doc))
        if per_doc
        else None,
        flags=SizeFlags(
            short=aggs["short"]["doc_count"],
            over_chunk_limit=aggs["over_chunk_limit"]["doc_count"],
            over_rerank_budget=aggs["over_rerank_budget"]["doc_count"],
        ),
        longest=[
            LongChunk(
                doc=h["_source"]["doc"],
                part=h["_source"].get("part", ""),
                chunk_index=h["_source"]["chunk_index"],
                tokens=h["_source"]["tokens"],
            )
            for h in response["hits"]["hits"]
        ],
    )
