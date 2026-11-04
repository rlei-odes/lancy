from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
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
    # Docling's PDF text-layer reader: pypdfium2, or Docling's own parser
    # (docling-parse), which leaves many glyphs undecoded (U+FFFD, `‘` read
    # as `Ô`); see docs/eval-plan.md.
    pdf_backend: Literal["docling_parse", "pypdfium2"] = "pypdfium2"
    # Table cells in PDFs read by a VLM (PaddleOCR-VL on vLLM) from each table
    # region, instead of TableFormer placing text-layer words into cells; see
    # lancy.tables. Measured with pypdfium2: private set reranked R@10 0.88 ->
    # 0.97; every ingest needs the vLLM instance (vllm-ocr).
    table_vlm: bool = True
    table_vlm_base_url: str = "http://spark:8003/v1"
    table_vlm_model: str = "paddleocr-vl"
    # Per table; the longest measured took 8 s.
    table_vlm_timeout_s: float = 300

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

    # App database (Turso, embedded): answer records, intake records, queue.
    app_db_path: Path = Path("data/lancy.db")
    # Files pushed through the DMS intake, kept per KB and document version;
    # the API writes them, the ingest worker reads them.
    intake_dir: Path = Path("data/intake")
    # The ingest worker reaches the API's internal job endpoints here, with
    # this token. Without a token the internal endpoints refuse every call.
    api_url: str = "http://localhost:8090"
    worker_token: SecretStr | None = None

    # The LLM on an OpenAI-compatible endpoint (Gemma on vLLM, on the Spark).
    llm_base_url: str = "http://spark:8000/v1"
    llm_model: str = "gemma-4-26b"
    llm_timeout_s: float = 300
    # Reranked passages the answer is written from.
    answer_passages: int = 10
    answer_max_tokens: int = 2048


@lru_cache
def settings() -> Settings:
    return Settings()
