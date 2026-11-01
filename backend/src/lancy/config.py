from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Endpoints and model names. Larger models or other hosts are configuration only."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    opensearch_url: str = "http://spark:9200"
    index: str = "lancy-chunks"

    embed_base_url: str = "http://spark:8001/v1"
    embed_model: str = "qwen3-embedding-4b"
    embed_dim: int = 2560
    # Qwen3-Embedding is instruction-aware on the query side only.
    embed_query_prefix: str = (
        "Instruct: Given a question, retrieve passages from technical and quality documents that answer it\nQuery: "
    )
    # Hugging Face tokenizer matching the embedder; HybridChunker counts tokens with it.
    tokenizer: str = "Qwen/Qwen3-Embedding-4B"
    chunk_max_tokens: int = 512

    rerank_url: str = "http://spark:8002/v1/rerank"
    rerank_model: str = "qwen3-reranker-4b"
    # Hybrid candidates passed to the reranker.
    rerank_candidates: int = 50

    # OpenSearch search pipeline, one of `lancy.search.SEARCH_PIPELINES`.
    search_pipeline: str = "lancy-rrf"


@lru_cache
def settings() -> Settings:
    return Settings()
