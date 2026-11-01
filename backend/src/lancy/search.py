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
TEXT_FIELDS = ["content", *(f"content.{lang}" for lang in LANGUAGES)]

# Every chunk is indexed under each language analyzer, so a query matches in
# whichever language the chunk is written in without per-chunk detection.
MAPPINGS: dict[str, Any] = {
    "dynamic_templates": [
        {"strings": {"match_mapping_type": "string", "mapping": {"type": "keyword"}}},
    ],
    "properties": {
        "content": {
            "type": "text",
            "analyzer": "standard",
            "fields": {lang: {"type": "text", "analyzer": analyzer} for lang, analyzer in LANGUAGES.items()},
        },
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
        hosts=s.opensearch_url, index=s.index, embedding_dim=s.embed_dim, mappings=MAPPINGS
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
    def run(self, query: str, query_embedding: list[float], kb: str, top_k: int = 20) -> dict[str, list[Document]]:
        raise NotImplementedError("HybridRetriever is async only; use run_async")

    @component.output_types(documents=list[Document])
    async def run_async(
        self, query: str, query_embedding: list[float], kb: str, top_k: int = 20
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
                                "must": {"multi_match": {"query": query, "fields": TEXT_FIELDS, "type": "best_fields"}},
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
