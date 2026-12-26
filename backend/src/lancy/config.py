import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import FilePath, SecretStr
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
    parse_timeout_s: float = 4800
    # How long the ingest worker may take to parse, chunk and embed one
    # version, a hung parser or model call included; the job over it fails and
    # the next one starts (lancy.worker). Above PARSE_TIMEOUT_S, which ends a
    # slow PDF with Docling's own account of the pages it read.
    ingest_job_timeout_s: float = 5400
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
    # What the reranker judges a passage by; it describes the corpus, so
    # another deployment sets its own, and a KB can override it (lancy.kbs).
    # Sent with every request in Qwen3-Reranker's prompt format; the vLLM
    # template only has a generic default (deploy/app/qwen3_reranker.jinja).
    # A stricter wording ("the specific information the question asks for,
    # not only the same names") lowered DMS answers 0.79 -> 0.76.
    rerank_instruction: str = (
        "Given a question about a manufacturer's technical, quality or regulatory documents, "
        "judge whether the passage contains information that answers it"
    )

    # OpenSearch search pipeline, one of `lancy.search.SEARCH_PIPELINES`.
    search_pipeline: str = "lancy-minmax"

    # App database (Turso, embedded): answer records, intake records, queue.
    app_db_path: Path = Path("data/lancy.db")
    # Files pushed through the DMS intake, kept per KB and document version;
    # the API writes them, the ingest worker reads them.
    intake_dir: Path = Path("data/intake")
    # The largest file a push may carry; a larger one is refused (413).
    # Set the same limit on the TLS proxy in front (e.g. client_max_body_size)
    # so oversized uploads are cut off before FastAPI spools them to disk.
    max_upload_mb: int = 200
    # URL schemes a pushed `external_url` (the link into the DMS) may use,
    # comma-separated: add the DMS's own handler (`http,https,mydms`).
    # javascript, data and vbscript are refused whatever is listed.
    external_url_schemes: str = "http,https"
    # Document sources (lancy.originals, docs/adr/0003-originals-from-the-dms.md):
    # a YAML file naming the systems a KB's originals can be fetched from,
    # each with its request template. None: every KB keeps its pushed files.
    document_sources: FilePath | None = None
    # Originals fetched from a document source, and pushed files once indexed
    # in a KB with one, by their SHA-256: a working set, not a copy of the
    # DMS. A file unused for `originals_cache_days` goes, and the least
    # recently used ones go first while the cache is over its size.
    originals_cache_dir: Path = Path("data/originals")
    originals_cache_days: float = 180
    originals_cache_max_gb: float = 20
    # Where the corpus ingest read its files (`--corpus-root`): the citation
    # viewer serves a corpus document's original from here, by its `doc`
    # path. Several, one per corpus, separated by `:`; the first that holds the
    # path is taken. None: corpus originals are not served (pushed ones always are).
    corpus_root: str | None = None
    # The ingest worker reaches the API's internal job endpoints here, with
    # this token. Without a token the internal endpoints refuse every call.
    api_url: str = "http://localhost:8090"
    worker_token: SecretStr | None = None

    # Login (lancy.auth). LDAP over TLS against the company's AD: a bind as
    # the user, then the user's entry with its direct groups (`memberOf`).
    # Without `ldap_url` only local accounts can log in.
    ldap_url: str | None = None  # ldaps://host:636
    # The bind name; `{username}` is replaced, e.g. "{username}@corp.example"
    # (AD user principal name) or "uid={username},ou=people,dc=corp,dc=example".
    ldap_bind_template: str = "{username}"
    ldap_base_dn: str = ""
    ldap_user_attribute: str = "sAMAccountName"
    ldap_display_name_attribute: str = "displayName"
    # Optional service account for the entry lookup; without it the user's
    # own bind searches.
    ldap_search_bind_dn: str | None = None
    ldap_search_bind_password: SecretStr | None = None
    # CA certificate of the directory's TLS certificate; the system's CAs
    # without it. The certificate is always verified. A file that is not
    # there stops the start (FilePath), not every login later.
    ldap_ca_file: FilePath | None = None
    ldap_timeout_s: int = 10  # whole seconds: ldap3 packs it into a socket option
    # Members of this group (its DN, as `memberOf` names it) administer
    # Lancy: KBs, their groups, service tokens, local accounts. Reading a KB
    # still needs one of its groups.
    admin_group: str | None = None
    # Login method: "ldap" (the directory above) or "oidc" (an OpenID Connect
    # provider such as Keycloak or Entra ID). The setup page can replace
    # these, except the secrets.
    login_method: str = "ldap"
    oidc_issuer: str | None = None  # https://idp.corp.example/realms/corp
    oidc_client_id: str = ""
    oidc_client_secret: SecretStr | None = None  # never saved by the setup page
    oidc_scopes: str = "openid profile email"
    oidc_username_claim: str = "preferred_username"
    oidc_display_name_claim: str = "name"
    oidc_groups_claim: str = "groups"
    oidc_admin_group: str | None = None  # as the groups claim names it, e.g. /lancy-admins
    oidc_ca_file: FilePath | None = None  # CA of the provider's TLS certificate; the system's CAs without it
    # Lancy's address as users open it; the OIDC redirect URI is
    # {public_url}/api/v1/auth/oidc/callback.
    public_url: str | None = None
    # Local accounts in the app database, for development and the eval.
    local_login: bool = False
    session_hours: float = 8
    # Send the session cookie over HTTPS only; off for local development.
    cookie_secure: bool = True
    # Login limit: after this many failed logins within the window, a user
    # name (counted since its last successful login) or a client address is
    # refused without asking the directory, until the oldest of them leaves
    # the window. Every attempt is a bind against AD, which locks accounts
    # after its own number of failures; keep the per-user limit below AD's.
    login_max_failures: int = 5
    login_max_failures_per_address: int = 20
    login_window_minutes: float = 15

    # The LLM on an OpenAI-compatible endpoint (Qwen4-35B-A3B on vLLM, on the Spark).
    llm_base_url: str = "http://spark:8000/v1"
    llm_model: str = "qwen4-35b-a3b"
    # The endpoint's key (vLLM's --api-key), sent as a Bearer token; none when
    # the endpoint checks none.
    llm_api_key: SecretStr | None = None
    # The wait for a reply (a non-streamed answer as a whole, between chunks
    # when streamed): longer than ANSWER_MAX_TOKENS at the LLM's speed.
    llm_timeout_s: float = 600
    # The thinking level, passed to the model's chat template as
    # `reasoning_effort` (Qwen4: xhigh, high, low or off); unset, the model's
    # own default (Qwen4: high), and nothing is sent.
    # The thinking level answers and the agent's turns think at unless one is
    # chosen. Low: as correct as the model's default (high) on the golden
    # sets, at about 38 % less time and tokens (docs/eval-plan.md). Empty:
    # the model's own default. Not sent to a model without thinking levels.
    llm_reasoning_effort: str | None = "low"
    # The thinking levels a person may choose per answer, comma-separated, as
    # the model's chat template names them (Qwen4: off, low, high; also
    # xhigh); empty for a model without thinking levels (Gemma 4), which hides
    # the choice. The default is LLM_REASONING_EFFORT, else the model's own.
    llm_thinking_levels: str = "off,low,high"
    # Reranked passages the answer is written from.
    answer_passages: int = 10
    # A thinking model's reasoning counts against it; Qwen4 has run past 16384
    # on a follow-up. About 455 s at its 54 tokens/s.
    answer_max_tokens: int = 24576
    # Batch analysis (lancy.analysis): a document longer than the model's
    # context is read in parts; one needing more than this many is skipped.
    analysis_max_parts: int = 8
    # A conversation scoped to chosen documents (lancy.scope) reads them whole
    # when the answer's prompt stays within this many tokens (and the model's
    # context leaves room for the answer); else it searches them. Below the
    # model's context: a long prompt holds much of the KV cache and waits
    # long before the first claim (docs/adr/0001-ask-about-documents.md).
    document_read_tokens: int = 100_000
    # The answer's room when the documents are read whole: a summary or a
    # comparison of whole documents runs longer than an answer from passages.
    document_answer_max_tokens: int = 32_768
    # An open follow-up's room (docs/adr/0002-open-follow-ups.md): a rewrite
    # of a long answer, or of a document scope read in full, runs long.
    open_answer_max_tokens: int = 32_768
    # Agent loop (lancy.agent): searches the LLM may add to the first one, and
    # reranked passages each of them returns.
    agent_searches: int = 3
    agent_search_passages: int = 5
    # How long the agent loop may take, its searches included; then the answer
    # is written from the passages found so far. On an idle LLM the loop takes
    # about 10 s, 36 s at the most seen; it runs long while the models are
    # busy, e.g. with an ingest.
    agent_timeout_s: float = 90

    def corpus_roots(self) -> list[Path]:
        return [Path(p) for p in (self.corpus_root or "").split(os.pathsep) if p]


@lru_cache
def settings() -> Settings:
    return Settings()
