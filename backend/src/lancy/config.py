from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Endpoints and model names. Larger models or other hosts are configuration only."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    opensearch_url: str = "http://spark:9200"
    index: str = "lancy-chunks-v2"

    embed_base_url: str = "http://spark:8001/v1"
    embed_model: str = "qwen3-embedding-4b"
    embed_dim: int = 2560
    # Qwen3-Embedding is instruction-aware on the query side only.
    embed_query_prefix: str = (
        "Instruct: Given a question, retrieve passages from technical and quality documents that answer it\nQuery: "
    )
    # Hugging Face tokenizer matching the embedder; HybridChunker counts tokens with it.
    tokenizer: str = "Qwen/Qwen3-Embedding-4B"
    chunk_max_tokens: int = 1024
    # Per-file limit for Docling's page pipeline; a file over it fails instead
    # of being indexed in part.
    parse_timeout_s: float = 2700
    # Docling JSON per file content; None parses every time.
    parse_cache_dir: Path | None = Path("data/parsed")

    # BM25 length normalisation on the keyword field. Below the usual 0.75:
    # chunk lengths range from a few lines to a full section, and one mention
    # in a long chunk still answers the question (carried over from Lancy 0.x).
    bm25_b: float = 0.6
    # Prepend the document title to the text the embedder sees.
    embed_doc_title: bool = True
    # Weight of the document-title field against the chunk text in keyword search.
    title_boost: float = 1.0

    rerank_url: str = "http://spark:8002/v1/rerank"
    rerank_model: str = "qwen3-reranker-4b"
    # Hybrid candidates passed to the reranker.
    rerank_candidates: int = 50
    # The reranker's --max-model-len. vLLM rejects a longer input (HTTP 400)
    # rather than truncating it, so every chunk plus query and prompt template
    # has to fit; the KB statistics count chunks that leave less than
    # `rerank_reserve_tokens` for those.
    rerank_max_tokens: int = 4096
    rerank_reserve_tokens: int = 512
    # Per request to the reranker; 50 candidates of 1024 tokens take seconds.
    rerank_timeout_s: float = 60
    # Prepend the document title to each candidate the reranker scores.
    rerank_doc_title: bool = True

    # OpenSearch search pipeline, one of `lancy.search.SEARCH_PIPELINES`.
    search_pipeline: str = "lancy-minmax"


@lru_cache
def settings() -> Settings:
    return Settings()
