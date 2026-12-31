"""The KBs a caller reads, their metadata filters, retrieval (the Retrieval
Probe, also the eval's), the chunk browser and KB statistics."""

import asyncio
import dataclasses
import time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from haystack import Document
from pydantic import BaseModel, Field

from lancy import (
    answering,
    auth,
    batch,
    clients,
    docsearch,
    entities,
    filters,
    kbs,
    retrieval_settings,
    scope,
    search,
    searches,
    stats,
)
from lancy.config import settings
from lancy.deps import caller, current_user, kb_filter, query_filter, readable_kb
from lancy.filters import Filters, clauses, facets

router = APIRouter()


@router.get("/api/v1/kbs")
async def readable_kbs(user: auth.User = Depends(caller(None))) -> list[dict]:
    """The KBs the user, or the API token, may read."""
    return await asyncio.to_thread(kbs.readable, user)


@router.get("/api/v1/kbs/{kb}/filters")
async def kb_filters(kb: str, user: auth.User = Depends(caller(None))) -> list[dict]:
    """The metadata filters the KB offers, each with what can be chosen,
    counted in documents of the current versions: `values` for a keyword
    field; `years`, `min` and `max` for a date. Readers of the KB, and admins
    for the documents page (which lists the KB's documents to them already)."""
    if not (user.is_admin and user.token is None and await asyncio.to_thread(kbs.exists, kb)):
        await readable_kb(kb, user)
    offered = await asyncio.to_thread(kbs.kb_filters, kb)
    return await facets(clients.os_client, settings().index, kb, offered)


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
    # Metadata filter: only fields the KB offers.
    filters: Filters = {}
    # The probe's view: the whole reranker pool, ranked (the first top_k are
    # what an answer would get), each passage with its score per sub-query
    # and the words the keyword search matched. Costs the search an
    # explanation per hit.
    explain: bool = False


class SubScore(BaseModel):
    raw: float  # the sub-query's own score: BM25, or the vector similarity
    fused: float  # its share as fused: normalized, or RRF's 1/(k+rank)


class ProbePassage(answering.Passage):
    # `score` is the final one: the reranker's when reranked, else the fused.
    # The sub-queries that found it.
    found_by: list[Literal["keyword", "vector"]]
    # Place and score after the hybrid search, before any reranking.
    fused_rank: int
    fused_score: float
    # With `explain`: per sub-query that found it.
    sub_scores: dict[Literal["keyword", "vector"], SubScore] = {}
    # With `explain`: the words of its text the keyword search matched.
    matched_terms: list[str] = []


class RetrieveResponse(BaseModel):
    passages: list[ProbePassage]
    # Wall time per step: embed, search, rerank (0 without reranking).
    timings_ms: dict[str, float]



@router.post("/api/v1/retrieve")
async def retrieve(request: RetrieveRequest, user: auth.User = Depends(caller("search"))) -> RetrieveResponse:
    """Retrieval Probe: ranked passages for a query. Also feeds the eval harness."""
    await readable_kb(request.kb, user)
    metadata = await kb_filter(request.kb, request.filters)
    top_k = request.top_k
    if request.explain:
        pool = request.rerank_candidates or (await asyncio.to_thread(retrieval_settings.current)).rerank_candidates
        top_k = max(top_k, pool)
    documents, timings = await answering.retrieve(
        request.query,
        request.kb,
        top_k,
        request.rerank,
        request.search_pipeline,
        request.title_boost,
        request.rerank_candidates,
        request.include_superseded,
        metadata,
        request.explain,
    )
    return RetrieveResponse(timings_ms=timings, passages=[_probe_passage(d) for d in documents])


def _probe_passage(d: Document) -> ProbePassage:
    m = d.meta
    return ProbePassage(**answering.passage(d).model_dump(), found_by=m["found_by"], fused_rank=m["fused_rank"],
                        fused_score=m["fused_score"], sub_scores=m.get("sub_scores", {}),
                        matched_terms=m.get("matched_terms", []))


class DocumentSearchRequest(BaseModel):
    query: str = Field(min_length=1)
    kb: str
    # Also search superseded and invalid versions of pushed documents.
    include_superseded: bool = False
    # Metadata filter: only fields the KB offers.
    filters: Filters = {}
    # Defaults to docsearch.POOL; the alternative exists for the eval.
    pool: int | None = Field(default=None, ge=10, le=200)


class DocumentHit(BaseModel):
    doc: str
    # From the document's metadata, where it has them (pushed documents).
    doc_title: str | None = None
    doc_id: str | None = None
    revision: str | None = None
    version: str | None = None
    document_type: str | None = None
    document_released_at: str | None = None
    external_url: str | None = None
    superseded: bool = False
    invalid: bool = False
    # The best passage's score (the reranker's); none for a name match.
    score: float | None = None
    # The searches that found any of its passages.
    found_by: list[Literal["keyword", "vector"]] = []
    # The words of its passages the keyword search matched, as first seen.
    matched_terms: list[str] = []
    # Its passages in the pool, best first; none for a name match.
    passages: list[ProbePassage] = []


class DocumentSearchResponse(BaseModel):
    # Best first, at most docsearch.MAX_DOCUMENTS.
    documents: list[DocumentHit]
    # Documents whose name holds every word of the query, or whose DMS ID is
    # the query, by path; also when among `documents`.
    named: list[DocumentHit]
    # The passages ranked (the pool the documents come from).
    candidates: int
    # Wall time per step: embed, search, rerank, named.
    timings_ms: dict[str, float]


def _hit(passages: list[Document]) -> DocumentHit:
    first = passages[0].meta
    found_by = {q for d in passages for q in d.meta.get("found_by", [])}
    terms: dict[str, str] = {}
    for d in passages:
        for w in d.meta.get("matched_terms", []):
            terms.setdefault(w.casefold(), w)
    return DocumentHit(
        doc=first["doc"],
        **{f: str(first[f]) for f in docsearch.FIELDS if first.get(f) is not None},
        superseded=bool(first.get("superseded")),
        invalid=bool(first.get("invalid")),
        score=passages[0].score if "fused_rank" in first else None,
        found_by=[q for q in search.SUB_QUERIES if q in found_by],
        matched_terms=list(terms.values()),
        passages=[_probe_passage(d) for d in passages] if "fused_rank" in first else [],
    )


@router.post("/api/v1/search/documents")
async def search_documents(request: DocumentSearchRequest,
                           user: auth.User = Depends(caller("search"))) -> DocumentSearchResponse:
    """Document search: the hybrid search over a pool of passages, reranked
    and grouped into documents (`lancy.docsearch`), with how each passage
    was found and the words the keyword search matched; and the documents
    the query names. Not saved: the app's searches are (`/api/v1/searches`)."""
    await readable_kb(request.kb, user)
    metadata = await kb_filter(request.kb, request.filters)
    return await _search_documents(request, metadata)


async def _search_documents(request: DocumentSearchRequest, metadata: filters.Filters) -> DocumentSearchResponse:
    """The document search, the KB and filter checked by the caller."""
    passages, timings = await answering.retrieve(
        request.query, request.kb, request.pool or docsearch.POOL, True, include_superseded=request.include_superseded,
        metadata=metadata, explain=True,
    )
    t0 = time.perf_counter()
    named = await docsearch.named(clients.os_client, settings().index, request.kb, request.query,
                                  request.include_superseded, clauses(metadata))
    timings["named"] = round((time.perf_counter() - t0) * 1000, 1)
    return DocumentSearchResponse(
        documents=[_hit(g) for g in docsearch.group(passages)],
        named=[_hit([d]) for d in named],
        candidates=len(passages),
        timings_ms=timings,
    )


class ScopeRequest(BaseModel):
    documents: list[str] = Field(min_length=1, max_length=scope.MAX_DOCUMENTS)


class ScopeDocument(BaseModel):
    doc: str
    tokens: int  # its chunks' stored token counts (the embedder's tokenizer)
    chunks: int


class ScopeSize(BaseModel):
    documents: list[ScopeDocument]
    # The answer's prompt with every chunk, estimated with a margin.
    tokens: int
    # The longest prompt read in full (DOCUMENT_READ_TOKENS, or the model's context less the answer's room).
    budget: int
    # Whether the documents would be read whole; else they are searched.
    fits: bool


@router.post("/api/v1/kbs/{kb}/scope")
async def scope_size(kb: str, request: ScopeRequest, user: auth.User = Depends(current_user)) -> ScopeSize:
    """A document scope's size before its first question, estimated from the
    chunks' stored token counts, so the composer can say whether it will be
    read in full (lancy.scope). The turn counts exactly."""
    await readable_kb(kb, user)
    return ScopeSize(**await scope.estimate(clients.os_client, settings().index, kb, list(dict.fromkeys(request.documents))))


class SearchSummary(BaseModel):
    id: str
    kb: str
    title: str  # the query until renamed
    query: str
    filters: dict = {}
    include_superseded: bool = False
    checked: list[str] = []  # the documents checked to ask about
    created_at: str
    updated_at: str  # when it was last searched


class ObjectHit(BaseModel):
    """A master data object beside the documents found (lancy.entities.objects_for_search)."""

    type: str
    type_label: str
    key: str
    label: str | None = None
    status: str | None = None
    documents: int  # linked to it in the KB
    events: int  # its ERP events
    named: bool  # the query names it; else documents found are about it


class SavedSearchResult(DocumentSearchResponse):
    objects: list[ObjectHit] = []


class SavedSearch(SearchSummary):
    result: SavedSearchResult  # as found when last searched


class SearchUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=searches.TITLE_CHARS)
    checked: list[str] | None = Field(default=None, max_length=scope.MAX_DOCUMENTS)


# The best documents whose subjects show as objects; those further down are often about something else.
OBJECT_DOCUMENTS = 5


async def _search_with_objects(request: DocumentSearchRequest, metadata: filters.Filters) -> SavedSearchResult:
    """The app's search: the documents, and the master data objects they and
    the query lead to. Not in the route API tokens use, whose `search` scope
    does not cover master data."""
    found = await _search_documents(request, metadata)
    objects = await asyncio.to_thread(entities.objects_for_search, request.kb, request.query,
                                      [d.doc for d in found.documents[:OBJECT_DOCUMENTS]])
    return SavedSearchResult(**found.model_dump(), objects=[ObjectHit(**o) for o in objects])


async def _saved(search_id: str, user: auth.User) -> dict:
    """The user's own search on a KB they may read; 404 for any other."""
    readable = {kb["name"] for kb in await asyncio.to_thread(kbs.readable, user)}
    found = await asyncio.to_thread(searches.get, user.id, search_id, readable)
    if found is None:
        raise HTTPException(status_code=404, detail="no such search")
    return found


@router.post("/api/v1/searches", status_code=201)
async def save_search(request: DocumentSearchRequest, user: auth.User = Depends(current_user)) -> SavedSearch:
    """A document search, run and saved with its result: the history shows
    it, and opening it shows the result as found. The same search again
    (query, KB, options) updates the saved one, its checked documents kept."""
    await readable_kb(request.kb, user)
    metadata = await kb_filter(request.kb, request.filters)
    result = await _search_with_objects(request, metadata)
    saved = await asyncio.to_thread(searches.save, user.id, request.kb, request.query, filters.dump(metadata) or None,
                                    request.include_superseded, result.model_dump())
    return SavedSearch(**saved)


@router.get("/api/v1/searches")
async def list_searches(user: auth.User = Depends(current_user)) -> list[SearchSummary]:
    """The user's saved searches, the most recent first, without their results."""
    readable = {kb["name"] for kb in await asyncio.to_thread(kbs.readable, user)}
    return [SearchSummary(**s) for s in await asyncio.to_thread(searches.list_for, user.id, readable)]


@router.get("/api/v1/searches/{search_id}")
async def get_search(search_id: str, user: auth.User = Depends(current_user)) -> SavedSearch:
    """A saved search with its result as found when it was last searched."""
    return SavedSearch(**await _saved(search_id, user))


@router.post("/api/v1/searches/{search_id}/run")
async def search_again(search_id: str, user: auth.User = Depends(current_user)) -> SavedSearch:
    """Search again with the same query and options; the new result replaces
    the saved one, the checked documents stay."""
    s = await _saved(search_id, user)
    result = await _search_with_objects(
        DocumentSearchRequest(query=s["query"], kb=s["kb"], include_superseded=s["include_superseded"]),
        filters.load(s["filters"]),
    )
    await asyncio.to_thread(searches.searched, search_id, result.model_dump())
    return SavedSearch(**await _saved(search_id, user))


@router.patch("/api/v1/searches/{search_id}")
async def update_search(search_id: str, request: SearchUpdate, user: auth.User = Depends(current_user)) -> SearchSummary:
    """Rename a saved search, or set the documents checked in it."""
    await _saved(search_id, user)
    if request.title is not None:
        title = " ".join(request.title.split())
        if not title:
            raise HTTPException(status_code=422, detail="the title is empty")
        await asyncio.to_thread(searches.rename, search_id, title)
    if request.checked is not None:
        await asyncio.to_thread(searches.set_checked, search_id, list(dict.fromkeys(request.checked)))
    return SearchSummary(**await _saved(search_id, user))


@router.delete("/api/v1/searches/{search_id}", status_code=204)
async def delete_search(search_id: str, user: auth.User = Depends(current_user)) -> None:
    """Hide the saved search."""
    await _saved(search_id, user)
    await asyncio.to_thread(searches.delete, search_id)


@router.get("/api/v1/kbs/{kb}/passages")
async def kb_passages(kb: str, ids: list[str] = Query(default=[], max_length=docsearch.POOL),
                      user: auth.User = Depends(caller("search"))) -> list[answering.Passage]:
    """Passages by chunk ID, in the order given, superseded ones included:
    the citation viewer opened from a document search."""
    await readable_kb(kb, user)
    if not ids:
        return []
    found = await search.by_ids(clients.os_client, settings().index, ids, [kb], include_superseded=True)
    return [answering.passage(dataclasses.replace(d, score=d.score or 0.0)) for d in found]


class ChunkOut(answering.Passage):
    chunk_index: int | None = None
    tokens: int | None = None


class ChunkPage(BaseModel):
    total: int
    chunks: list[ChunkOut]
    # The documents among the matching chunks (all of the KB's without a
    # filter), each with its chunk count: the browser's document selection.
    documents: list[dict]


@router.get("/api/v1/kbs/{kb}/chunk-documents")
async def kb_chunk_documents(kb: str, name: str = "", limit: int = Query(search.FIND_DOCUMENTS, ge=1, le=batch.MAX_DOCUMENTS),
                             filters: str | None = Query(None, description="JSON: the metadata filter"),
                             user: auth.User = Depends(caller("chunks:read"))) -> dict:
    """Chunk browser and batch analysis: the KB's documents whose path
    contains `name`, under the metadata filter, with chunk counts and token
    sizes; the first `limit` by path, and how many match."""
    await readable_kb(kb, user)
    metadata = await query_filter(kb, filters)
    return await search.find_documents(clients.os_client, settings().index, kb, name, limit,
                                       clauses(metadata))


class MatchRequest(BaseModel):
    lines: list[str] = Field(max_length=batch.MAX_DOCUMENTS)


@router.post("/api/v1/kbs/{kb}/documents/match")
async def kb_match_documents(kb: str, request: MatchRequest, user: auth.User = Depends(caller("chunks:read"))) -> dict:
    """Batch analysis: pasted lines (DMS numbers, document paths or file
    names, one per line) matched to the KB's documents; a DMS number names
    its current version. {found: [{line, doc}], missing: [line]}."""
    await readable_kb(kb, user)
    documents = await search.document_ids(clients.os_client, settings().index, kb)
    return search.match_lines(request.lines, documents)


@router.get("/api/v1/kbs/{kb}/chunks")
async def kb_chunks(
    kb: str, doc: str | None = None, text: str | None = None, offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100), filters: str | None = Query(None, description="JSON: the metadata filter"),
    user: auth.User = Depends(caller("chunks:read")),
) -> ChunkPage:
    """Chunk browser: a KB's chunks in document order, or those containing
    every word of `text` by relevance; optionally of one document, or under
    the metadata filter."""
    await readable_kb(kb, user)
    metadata = await query_filter(kb, filters)
    page = await search.browse(clients.os_client, settings().index, kb, doc, text, offset, limit, clauses(metadata))
    return ChunkPage(
        total=page["total"],
        documents=page["documents"],
        # In document order the hits have no score.
        chunks=[ChunkOut(**answering.passage(dataclasses.replace(d, score=d.score or 0.0)).model_dump(),
                         chunk_index=d.meta.get("chunk_index"), tokens=d.meta.get("tokens")) for d in page["chunks"]],
    )


@router.get("/api/v1/kbs/{kb}/stats")
async def kb_stats(kb: str, user: auth.User = Depends(caller("stats"))) -> stats.KbStats:
    """Chunk counts and size distribution of a knowledge base."""
    await readable_kb(kb, user)
    return await stats.kb_stats(clients.os_client, settings().index, kb)
