"""OpenSearch index, search pipelines and the hybrid retriever.

Fusion runs inside OpenSearch (search pipeline with RRF or score
normalization). Haystack's OpenSearchHybridRetriever runs BM25 and k-NN as two
requests and fuses client-side with a DocumentJoiner, so the hybrid query is
issued here directly.
"""

from typing import Any

from haystack import Document, component
from haystack_integrations.document_stores.opensearch import OpenSearchDocumentStore
from opensearchpy import AsyncOpenSearch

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


SETTINGS: dict[str, Any] = {
    "index.knn": True,
    "similarity": {"lancy_bm25": {"type": "BM25", "b": settings().bm25_b}},
}

# Keyword search reads two fields: `content` (the chunk with its heading path,
# as shown and cited) with the lowered BM25 `b`, and `doc_title` (the file
# name as words) with its own boost, so a question naming a product finds its
# sheet even where the section never says the name.
MAPPINGS: dict[str, Any] = {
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
    },
}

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

# Candidates each sub-query contributes before fusion.
CANDIDATES = 100


def document_store() -> OpenSearchDocumentStore:
    s = settings()
    return OpenSearchDocumentStore(
        hosts=s.opensearch_url, index=s.index, embedding_dim=s.embed_dim, mappings=MAPPINGS, settings=SETTINGS
    )


def client() -> AsyncOpenSearch:
    return AsyncOpenSearch(hosts=settings().opensearch_url)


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
        self, query: str, query_embedding: list[float], kb: str, top_k: int = 20, title_boost: float = 1.0
    ) -> dict[str, list[Document]]:
        raise NotImplementedError("HybridRetriever is async only; use run_async")

    @component.output_types(documents=list[Document])
    async def run_async(
        self, query: str, query_embedding: list[float], kb: str, top_k: int = 20, title_boost: float = 1.0
    ) -> dict[str, list[Document]]:
        kb_filter = {"term": {"kb": kb}}
        body = {
            "size": top_k,
            "_source": {"excludes": ["embedding"]},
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
                            }
                        },
                        {
                            "knn": {
                                "embedding": {"vector": query_embedding, "k": CANDIDATES, "filter": kb_filter}
                            }
                        },
                    ]
                }
            },
        }
        response = await self.os_client.search(
            index=self.index, body=body, params={"search_pipeline": self.search_pipeline}
        )
        documents = []
        for hit in response["hits"]["hits"]:
            source = hit["_source"]
            content = source.pop("content")
            documents.append(Document(id=hit["_id"], content=content, meta=source, score=hit["_score"]))
        return {"documents": documents}
