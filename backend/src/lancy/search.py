"""OpenSearch index, search pipelines and the hybrid retriever.

Fusion runs inside OpenSearch (search pipeline with RRF or score
normalization). Haystack's OpenSearchHybridRetriever runs BM25 and k-NN as two
requests and fuses client-side with a DocumentJoiner, so the hybrid query is
issued here directly.
"""

import re
from dataclasses import replace
from typing import Any
from urllib.parse import unquote

from haystack import Document, component
from haystack_integrations.document_stores.opensearch import OpenSearchDocumentStore
from opensearchpy import AsyncOpenSearch, NotFoundError, RequestError
from opensearchpy.helpers import async_scan

from lancy.config import settings

LANGUAGES = {"de": "german", "en": "english", "fr": "french", "it": "italian"}


def _fields(name: str) -> list[str]:
    return [name, *(f"{name}.{lang}" for lang in LANGUAGES)]


def _multilingual(similarity: str | None = None) -> dict[str, Any]:
    """A text field indexed under each language analyzer, so a query matches in
    whichever language the chunk is written in without per-chunk detection."""
    extra = {"similarity": similarity} if similarity else {}
    return {
        "type": "text",
        "analyzer": "standard",
        **extra,
        "fields": {lang: {"type": "text", "analyzer": analyzer, **extra} for lang, analyzer in LANGUAGES.items()},
    }


def index_settings() -> dict[str, Any]:
    """The index settings, built when asked for, from the current settings."""
    return {
        "index.knn": True,
        "similarity": {"lancy_bm25": {"type": "BM25", "b": settings().bm25_b}},
    }


# Keyword search reads two fields: `content` (the chunk with its heading path,
# as shown and cited) with the lowered BM25 `b`, and `doc_title` (the DMS title
# with the file name, or the file name; `parsing.doc_title`) with its own boost,
# so a question naming a product finds its sheet even where the section never
# says the name.
def mappings() -> dict[str, Any]:
    """The index mappings, built when asked for, from the current settings."""
    return {
        "dynamic_templates": [
            {"strings": {"match_mapping_type": "string", "mapping": {"type": "keyword"}}},
        ],
        "properties": {
            "content": _multilingual(similarity="lancy_bm25"),
            "doc_title": _multilingual(),
            "part": {"type": "keyword"},
            "tokens": {"type": "integer"},
            "chars": {"type": "integer"},
            "embedding": {
                "type": "knn_vector",
                "dimension": settings().embed_dim,
                "method": {"name": "hnsw", "engine": "faiss", "space_type": "cosinesimil"},
            },
            "kb": {"type": "keyword"},
            "doc": {"type": "keyword"},
            "attachment": {"type": "keyword"},
            "chunk_index": {"type": "integer"},
            "page_start": {"type": "integer"},
            "page_end": {"type": "integer"},
            **{
                # Pushed documents (lancy.intake). The DMS fields are keywords
                # through the dynamic template; these need their own types.
                # Metadata outside the fixed set, as pushed: one field however
                # many keys arrive, each key still filterable (extra.<key>).
                "extra": {"type": "flat_object"},
                # YYYY-MM-DD, filtered by range and by year.
                "document_created_at": {"type": "date"},
                "document_released_at": {"type": "date"},
                # Detected per part at ingest (lancy.parsing.part_language), for
                # every document; `language` is the DMS's, where pushed.
                "detected_language": {"type": "keyword"},
                # Set on every chunk of a version that is not the document's
                # current one, or that was set invalid; such chunks are not
                # searched unless asked for. Chunks without the fields (corpus
                # ingests) are searched.
                "superseded": {"type": "boolean"},
                "invalid": {"type": "boolean"},
                # Master-data entity links (ADR 0005), e.g. "project:M47119".
                # Updated in place via bulk/update_by_query without re-embedding.
                "entities_subject": {"type": "keyword"},
                "entities_mention": {"type": "keyword"},
                # For the citation viewer: page boxes (lancy.parsing.boxes) and the
                # Docling items of the chunk; stored, not indexed.
                "boxes": {"type": "object", "enabled": False},
                "refs": {"type": "object", "enabled": False},
            },
        },
    }

# Added to an index created before them; OpenSearch adds new fields to an
# existing mapping in place.
_ADDED_FIELDS = ("extra", "superseded", "invalid", "boxes", "refs", "document_created_at", "document_released_at",
                 "detected_language", "entities_subject", "entities_mention")

SEARCH_PIPELINES: dict[str, dict[str, Any]] = {
    "lancy-rrf": {
        "phase_results_processors": [
            {"score-ranker-processor": {"combination": {"technique": "rrf", "rank_constant": 60}}}
        ]
    },
    "lancy-minmax": {
        "phase_results_processors": [
            {
                "normalization-processor": {
                    "normalization": {"technique": "min_max"},
                    "combination": {"technique": "arithmetic_mean"},
                }
            }
        ]
    },
}

# The same pipelines with each hit's score explained per sub-query, for the
# Retrieval Probe (`explain`): the response processor reads the search's
# `explain` and adds nothing without it, but the probe alone asks for it.
EXPLAINED = "-explained"
SEARCH_PIPELINES |= {
    f"{name}{EXPLAINED}": body | {"response_processors": [{"hybrid_score_explanation": {}}]}
    for name, body in list(SEARCH_PIPELINES.items())
}

# The hybrid query's sub-queries by name, in their order in the query: a hit
# lists those that found it (`found_by`).
SUB_QUERIES = ("keyword", "vector")

# Marks around the words a highlight matched; text no passage holds.
# (A control character at the very start of a field is dropped.)
_MARK = ("⟦hit⟧", "⟦/hit⟧")

# Candidates each sub-query contributes before fusion.
CANDIDATES = 100

# Fields a search does not return: the vector, and the page boxes and item
# references, which only the citation viewer reads (`positions`).
HIDDEN = ["embedding", "boxes", "refs"]


def document_store() -> OpenSearchDocumentStore:
    s = settings()
    return OpenSearchDocumentStore(
        hosts=s.opensearch_url, index=s.index, embedding_dim=s.embed_dim, mappings=mappings(), settings=index_settings()
    )


def client() -> AsyncOpenSearch:
    return AsyncOpenSearch(hosts=settings().opensearch_url)


async def ensure_mapping(os_client: AsyncOpenSearch) -> None:
    """Create the index as the document store would on its first write (so
    reads before any document find an empty index, not none), or add the
    fields added since it was created (pushed documents, page boxes)."""
    index = settings().index
    if not await os_client.indices.exists(index=index):
        try:
            await os_client.indices.create(index=index, body={"mappings": mappings(), "settings": index_settings()})
            return
        except RequestError as exc:
            # Another process (the API, the worker) created it meanwhile.
            if exc.error != "resource_already_exists_exception":
                raise
    properties = {f: mappings()["properties"][f] for f in _ADDED_FIELDS}
    await os_client.indices.put_mapping(index=index, body={"properties": properties})


def entities_index() -> str:
    """Small OpenSearch index for fast prefix/fuzzy entity autocomplete (`@` mentions, find_entity)."""
    return f"{settings().index}-entities"


def entities_settings() -> dict[str, Any]:
    return {
        "analysis": {
            "tokenizer": {
                "lancy_edge_ngram": {
                    "type": "edge_ngram",
                    "min_gram": 1,
                    "max_gram": 20,
                    "token_chars": ["letter", "digit"],
                }
            },
            "analyzer": {
                "lancy_prefix": {
                    "type": "custom",
                    "tokenizer": "lancy_edge_ngram",
                    "filter": ["lowercase"],
                },
                "lancy_prefix_search": {
                    "type": "custom",
                    "tokenizer": "standard",
                    "filter": ["lowercase"],
                },
            },
        }
    }


def entities_mappings() -> dict[str, Any]:
    prefix_fields = {
        "prefix": {"type": "text", "analyzer": "lancy_prefix", "search_analyzer": "lancy_prefix_search"},
        "text": {"type": "text", "analyzer": "standard"},
    }
    return {
        "properties": {
            "entity_id": {"type": "long"},
            "type": {"type": "keyword"},
            "key": {"type": "keyword", "fields": prefix_fields},
            "key_norm": {"type": "keyword", "fields": prefix_fields},
            "aliases": {"type": "keyword", "fields": prefix_fields},
            "aliases_norm": {"type": "keyword", "fields": prefix_fields},
            "label": {
                **_multilingual(),
                "fields": {
                    **_multilingual()["fields"],
                    "prefix": {"type": "text", "analyzer": "lancy_prefix", "search_analyzer": "lancy_prefix_search"},
                },
            },
            "status": {"type": "keyword"},
            "active": {"type": "boolean"},
            "attributes": {"type": "flat_object"},
            "updated_at": {"type": "date"},
        }
    }


async def ensure_entities_index(os_client: AsyncOpenSearch) -> None:
    """Create the small `<index>-entities` lookup index if it does not exist yet."""
    index = entities_index()
    if await os_client.indices.exists(index=index):
        return
    try:
        await os_client.indices.create(
            index=index,
            body={"mappings": entities_mappings(), "settings": entities_settings()},
        )
    except RequestError as exc:
        if exc.error != "resource_already_exists_exception":
            raise


async def ensure_search_pipelines(os_client: AsyncOpenSearch) -> None:
    for name, body in SEARCH_PIPELINES.items():
        await os_client.transport.perform_request("PUT", f"/_search/pipeline/{name}", body=body)


@component
class HybridRetriever:
    """BM25 over all language fields plus k-NN, fused by an OpenSearch search pipeline."""

    def __init__(self, os_client: AsyncOpenSearch, index: str, search_pipeline: str) -> None:
        self.os_client = os_client
        self.index = index
        self.search_pipeline = search_pipeline

    @component.output_types(documents=list[Document])
    def run(
        self,
        query: str,
        query_embedding: list[float],
        kbs: list[str],
        top_k: int = 20,
        title_boost: float = 1.0,
        include_superseded: bool = False,
        filters: list[dict] | None = None,
        explain: bool = False,
    ) -> dict[str, list[Document]]:
        raise NotImplementedError("HybridRetriever is async only; use run_async")

    @component.output_types(documents=list[Document])
    async def run_async(
        self,
        query: str,
        query_embedding: list[float],
        kbs: list[str],
        top_k: int = 20,
        title_boost: float = 1.0,
        include_superseded: bool = False,
        filters: list[dict] | None = None,
        explain: bool = False,
    ) -> dict[str, list[Document]]:
        """`explain`: each hit also with its score per sub-query and the words
        the keyword search matched in its text (`search.details`); costs the
        search an explanation per hit, so the probe alone asks for it."""
        # The KBs the user may read (lancy.kbs), filtered inside both
        # sub-queries: a chunk of any other KB is never a candidate. The
        # metadata filter (lancy.filters) sits beside it.
        if not kbs:
            raise ValueError("a search names the KBs it may read")
        hidden = [] if include_superseded else [{"term": {"superseded": True}}, {"term": {"invalid": True}}]
        kb_filter = {"bool": {"filter": [{"terms": {"kb": kbs}}, *(filters or [])], "must_not": hidden}}
        body = {
            "size": top_k,
            "_source": {"excludes": HIDDEN},
            "query": {
                "hybrid": {
                    "queries": [
                        {
                            "bool": {
                                # cross_fields scores each term by its best field,
                                # so a product name in both the text and the title
                                # counts once, as in one combined field. Summing
                                # the fields would count it twice and rank chunks
                                # that merely name the product first.
                                # Fields are grouped by analyzer, so each language
                                # scores on its own and the best one wins.
                                "must": {
                                    "multi_match": {
                                        "query": query,
                                        "type": "cross_fields",
                                        "fields": [*_fields("content"), *(f"{f}^{title_boost}" for f in _fields("doc_title"))],
                                    }
                                },
                                "filter": [kb_filter],
                                "_name": SUB_QUERIES[0],
                            }
                        },
                        {
                            "knn": {
                                # At least as many as asked for, so a reranker pool over
                                # CANDIDATES still gets its k-NN share.
                                "embedding": {"vector": query_embedding, "k": max(CANDIDATES, top_k), "filter": kb_filter,
                                              "_name": SUB_QUERIES[1]}
                            }
                        },
                    ]
                }
            },
        }
        params = {"search_pipeline": self.search_pipeline}
        if explain:
            params = {"search_pipeline": self.search_pipeline + EXPLAINED, "explain": "true"}
            body["highlight"] = {
                "fields": {f: {} for f in _fields("content")},
                "number_of_fragments": 0, "pre_tags": [_MARK[0]], "post_tags": [_MARK[1]],
            }
        response = await self.os_client.search(index=self.index, body=body, params=params)
        return {"documents": [_with_details(d, hit) for d, hit in zip(_documents(response), response["hits"]["hits"])]}


def _with_details(d: Document, hit: dict) -> Document:
    """The document with the sub-queries that found it (`found_by`, always
    in the response) and, from an explained search, its score per
    sub-query (`sub_scores`: raw and as fused) and the words the keyword
    search matched (`matched_terms`)."""
    found_by = [q for q in SUB_QUERIES if q in hit.get("matched_queries", [])]
    meta = {"found_by": found_by}
    if explanation := hit.get("_explanation"):
        # One detail per sub-query that found the hit, in query order: its
        # fused share (normalized, or RRF's 1/(k+rank)), and below it the
        # sub-query's own explanation with its raw score.
        meta["sub_scores"] = {
            q: {"raw": detail["details"][0]["value"], "fused": detail["value"]}
            for q, detail in zip(found_by, explanation["details"])
        }
    if highlight := hit.get("highlight"):
        meta["matched_terms"] = sorted({
            w for fragments in highlight.values() for f in fragments
            for w in re.findall(f"{re.escape(_MARK[0])}(.*?){re.escape(_MARK[1])}", f)
        }, key=str.casefold)
    return replace(d, meta=d.meta | meta)


def _documents(response: dict) -> list[Document]:
    documents = []
    for hit in response["hits"]["hits"]:
        source = hit["_source"]
        content = source.pop("content")
        documents.append(Document(id=hit["_id"], content=content, meta=source, score=hit["_score"]))
    return documents


# Documents listed for the chunk browser's selection, at most.
BROWSE_DOCUMENTS = 10_000


async def browse(
    os_client: AsyncOpenSearch, index: str, kb: str, doc: str | None, text: str | None, offset: int, limit: int,
    filters: list[dict] | None = None,
) -> dict:
    """A KB's chunks for the chunk browser, in document order (by relevance
    when `text` is given), superseded and invalid ones included and marked:
    {total, chunks: [Document], documents: [{doc, chunks}]}."""
    clauses: list[dict] = [{"term": {"kb": kb}}, *(filters or [])]
    if doc:
        clauses.append({"term": {"doc": doc}})
    query: dict = {"bool": {"filter": clauses}}
    if text:
        query["bool"]["must"] = {"multi_match": {"query": text, "fields": _fields("content"), "operator": "and"}}
    body = {
        "from": offset,
        "size": limit,
        "track_total_hits": True,
        "_source": {"excludes": HIDDEN},
        "query": query,
        "aggs": {"docs": {"terms": {"field": "doc", "size": BROWSE_DOCUMENTS, "order": {"_key": "asc"}}}},
    }
    if not text:
        body["sort"] = [{"doc": "asc"}, {"part": "asc"}, {"chunk_index": "asc"}]
    response = await os_client.search(index=index, body=body)
    return {
        "total": response["hits"]["total"]["value"],
        "chunks": _documents(response),
        "documents": [{"doc": b["key"], "chunks": b["doc_count"]} for b in response["aggregations"]["docs"]["buckets"]],
    }


async def by_ids(
    os_client: AsyncOpenSearch, index: str, ids: list[str], kbs: list[str], include_superseded: bool = False,
    filters: list[dict] | None = None,
) -> list[Document]:
    """The chunks with these IDs, in the order given, under the same KB,
    version and metadata filter as a search: a chunk deleted, withdrawn or re-indexed
    since is left out. Scores are not meaningful (a filter only)."""
    if not kbs:
        raise ValueError("a lookup names the KBs it may read")
    if not ids:
        return []
    hidden = [] if include_superseded else [{"term": {"superseded": True}}, {"term": {"invalid": True}}]
    body = {
        "size": len(ids),
        "_source": {"excludes": HIDDEN},
        "query": {"bool": {"filter": [{"ids": {"values": ids}}, {"terms": {"kb": kbs}}, *(filters or [])],
                           "must_not": hidden}},
    }
    found = {d.id: d for d in _documents(await os_client.search(index=index, body=body))}
    return [found[i] for i in ids if i in found]


# Chunks of one document, at most; well above the largest in the corpora.
POSITIONS = 5000


async def positions(os_client: AsyncOpenSearch, index: str, kb: str, doc: str) -> list[dict]:
    """Where each chunk of a document sits, for the citation viewer and the
    chunk browser: id, part, chunk_index, pages, token count, boxes (empty for formats without pages) and the
    Docling items it is made of (both empty for chunks indexed before they were
    stored), superseded and invalid ones included."""
    body = {
        "size": POSITIONS,
        "_source": ["part", "chunk_index", "page_start", "page_end", "tokens", "boxes", "refs"],
        "query": {"bool": {"filter": [{"term": {"kb": kb}}, {"term": {"doc": doc}}]}},
        "sort": [{"part": "asc"}, {"chunk_index": "asc"}],
    }
    response = await os_client.search(index=index, body=body)
    return [{"id": h["_id"], "part": h["_source"].get("part", ""), "chunk_index": h["_source"].get("chunk_index"),
             "page_start": h["_source"].get("page_start"), "page_end": h["_source"].get("page_end"),
             "tokens": h["_source"].get("tokens"),
             "boxes": h["_source"].get("boxes") or [], "refs": h["_source"].get("refs") or []}
            for h in response["hits"]["hits"]]


def collapse(documents: list[Document]) -> list[Document]:
    """Passages with the same text from different documents (one file
    pushed under several document IDs) as one: the best of them, in its
    place in the ranking, with the others named in `also_in`. The best:
    highest score, then not superseded or invalid, then by `doc`, so the
    same one is kept in every search."""
    groups: dict[str, list[Document]] = {}
    for d in documents:
        groups.setdefault(d.content or "", []).append(d)
    out = []
    for d in documents:
        group = groups.get(d.content or "")
        if group is None:
            continue  # its group is placed already
        del groups[d.content or ""]
        best = min(group, key=lambda x: (-(x.score or 0), bool(x.meta.get("superseded") or x.meta.get("invalid")),
                                         x.meta.get("doc", "")))
        others = [x for x in group if x is not best and x.meta.get("doc") != best.meta.get("doc")]
        if others:
            best = replace(best, meta=best.meta | {"also_in": [
                {k: x.meta.get(k) for k in ("doc", "doc_title", "doc_id", "revision", "version")} for x in others]})
        out.append(best)
    return out


async def chunk_ids(os_client: AsyncOpenSearch, index: str, kb: str, doc: str) -> set[str]:
    """The IDs of a document's chunks; none before the index exists."""
    query = {"query": {"bool": {"filter": [{"term": {"kb": kb}}, {"term": {"doc": doc}}]}}, "_source": False}
    try:
        return {hit["_id"] async for hit in async_scan(os_client, index=index, query=query)}
    except NotFoundError:
        return set()


async def delete_ids(os_client: AsyncOpenSearch, index: str, kb: str, ids: set[str]) -> int:
    """Remove these chunks of a KB; returns how many went."""
    if not ids:
        return 0
    response = await os_client.delete_by_query(
        index=index, body={"query": {"bool": {"filter": [{"term": {"kb": kb}}, {"ids": {"values": sorted(ids)}}]}}},
        params={"refresh": "true"},
    )
    if response.get("failures"):
        raise RuntimeError(f"deleting chunks: {len(response['failures'])} failed")
    return response["deleted"]


async def has_document(os_client: AsyncOpenSearch, index: str, kb: str, doc: str) -> bool:
    """Whether the KB has chunks of this document."""
    body = {"query": {"bool": {"filter": [{"term": {"kb": kb}}, {"term": {"doc": doc}}]}}}
    return (await os_client.count(index=index, body=body))["count"] > 0


# Documents a name search returns, at most.
FIND_DOCUMENTS = 50


def wildcard_escape(text: str) -> str:
    """The text as a literal inside a wildcard pattern."""
    return "".join("\\" + c if c in "*?\\" else c for c in text)


async def find_documents(os_client: AsyncOpenSearch, index: str, kb: str, name: str, limit: int = FIND_DOCUMENTS,
                         filters: list[dict] | None = None) -> dict:
    """A KB's documents whose path contains `name` (any case; all when empty),
    by path, each with its chunk count, token sizes (smallest, median,
    largest) and whether it is superseded or invalid, for the chunk browser:
    {total, documents: [{doc, chunks, tokens: {min, median, max}, superseded, invalid}]}."""
    clauses: list[dict] = [{"term": {"kb": kb}}, *(filters or [])]
    if name.strip():
        clauses.append({"wildcard": {"doc": {"value": f"*{wildcard_escape(name.strip())}*", "case_insensitive": True}}})
    body = {
        "size": 0,
        "query": {"bool": {"filter": clauses}},
        "aggs": {
            "count": {"cardinality": {"field": "doc"}},
            "docs": {
                "terms": {"field": "doc", "size": limit, "order": {"_key": "asc"}},
                "aggs": {
                    "tokens": {"stats": {"field": "tokens"}},
                    "median": {"percentiles": {"field": "tokens", "percents": [50]}},
                    "superseded": {"filter": {"term": {"superseded": True}}},
                    "invalid": {"filter": {"term": {"invalid": True}}},
                },
            },
        },
    }
    response = await os_client.search(index=index, body=body)
    aggs = response["aggregations"]
    return {
        "total": aggs["count"]["value"],
        "documents": [
            {
                "doc": b["key"],
                "chunks": b["doc_count"],
                "tokens": {"min": int(b["tokens"]["min"] or 0), "median": round(next(iter(b["median"]["values"].values())) or 0),
                           "max": int(b["tokens"]["max"] or 0)},
                "superseded": b["superseded"]["doc_count"] > 0,
                "invalid": b["invalid"]["doc_count"] > 0,
            }
            for b in aggs["docs"]["buckets"]
        ],
    }


async def document_ids(os_client: AsyncOpenSearch, index: str, kb: str) -> list[dict]:
    """Every document of the KB with its DMS number, if pushed, and whether
    it is current: [{doc, doc_id, current}], for matching pasted lines."""
    body = {
        "size": 0,
        "query": {"bool": {"filter": [{"term": {"kb": kb}}]}},
        "aggs": {"docs": {"terms": {"field": "doc", "size": BROWSE_DOCUMENTS}, "aggs": {
            "doc_id": {"terms": {"field": "doc_id", "size": 1}},
            "hidden": {"filter": {"bool": {"should": [{"term": {"superseded": True}}, {"term": {"invalid": True}}]}}},
        }}},
    }
    response = await os_client.search(index=index, body=body)
    return [{"doc": b["key"], "doc_id": next((x["key"] for x in b["doc_id"]["buckets"]), None),
             "current": b["hidden"]["doc_count"] == 0}
            for b in response["aggregations"]["docs"]["buckets"]]


def match_lines(lines: list[str], documents: list[dict]) -> dict:
    """Pasted lines matched to documents: a DMS number (its current version),
    a document path, or a file name, any case. {found: [{line, doc}],
    missing: [line]}; a line matching several documents takes them all."""
    by_id: dict[str, list[str]] = {}
    by_name: dict[str, list[str]] = {}
    for d in documents:
        if d["doc_id"] and d["current"]:
            by_id.setdefault(d["doc_id"].casefold(), []).append(d["doc"])
        by_name.setdefault(d["doc"].casefold(), []).append(d["doc"])
        # A pushed version's path is quoted (lancy.intake.doc_path).
        by_name.setdefault(unquote(d["doc"].rsplit("/", 1)[-1]).casefold(), []).append(d["doc"])
    found, missing = [], []
    for line in dict.fromkeys(x.strip() for x in lines if x.strip()):
        docs = by_id.get(line.casefold()) or by_name.get(line.casefold())
        if docs:
            found += [{"line": line, "doc": d} for d in sorted(set(docs))]
        else:
            missing.append(line)
    return {"found": found, "missing": missing}
