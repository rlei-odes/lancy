"""Document search: the hybrid search's passages grouped into documents, and
documents whose name or DMS ID holds the query.

OpenSearch's field collapsing does not combine with the hybrid query's score
fusion (build-vs-use), so the reranked pool is grouped here: a document
ranks where its best passage ranks and keeps its passages in rank order.
A pool of `POOL` passages yields up to `MAX_DOCUMENTS` documents; the hybrid
query cannot page deeper, so this is the top of the ranking, not every
document that matches.
"""

import re

from haystack import Document
from opensearchpy import AsyncOpenSearch

from lancy import search

# Passages ranked (and reranked) for one document search. A pool of 100
# ranked the same documents first on the dms and sds golden sets (Doc@1..10
# within 0.01) and only lengthened the tail, at twice the reranking time.
POOL = 50
# Documents returned, at most.
MAX_DOCUMENTS = 30
# Documents named by the query, at most.
MAX_NAMED = 5

# Document fields a hit shows, from its passages' metadata.
FIELDS = ("doc_title", "doc_id", "revision", "version", "document_type", "document_released_at", "external_url")


def group(passages: list[Document]) -> list[list[Document]]:
    """The passages by document, documents in the order of their best
    passage, each document's passages in rank order."""
    groups: dict[str, list[Document]] = {}
    for d in passages:
        groups.setdefault(d.meta["doc"], []).append(d)
    return list(groups.values())[:MAX_DOCUMENTS]


def _terms(query: str) -> list[str]:
    """The words of a query a name must hold: two characters or more."""
    return [w for w in re.split(r"\s+", query.strip()) if len(w) >= 2]


async def named(
    os_client: AsyncOpenSearch, index: str, kb: str, query: str, include_superseded: bool, filters: list[dict],
) -> list[Document]:
    """Documents whose path holds every word of the query (any case), or
    whose DMS ID is the query: one chunk each, for its metadata. Under the
    same version and metadata filter as the search."""
    terms = _terms(query)
    if not terms:
        return []
    hidden = [] if include_superseded else [{"term": {"superseded": True}}, {"term": {"invalid": True}}]
    by_name = {"bool": {"filter": [
        {"wildcard": {"doc": {"value": f"*{search.wildcard_escape(w)}*", "case_insensitive": True}}} for w in terms
    ]}}
    by_id = {"term": {"doc_id": {"value": query.strip(), "case_insensitive": True}}}
    body = {
        "size": MAX_NAMED,
        "_source": {"excludes": search.HIDDEN},
        "query": {"bool": {
            "filter": [{"term": {"kb": kb}}, *filters],
            "should": [by_name, by_id],
            "minimum_should_match": 1,
            "must_not": hidden,
        }},
        # One chunk per document, documents by path.
        "collapse": {"field": "doc"},
        "sort": [{"doc": "asc"}],
    }
    return search._documents(await os_client.search(index=index, body=body))
