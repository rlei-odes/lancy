# Deployment

Lancy needs two things:

- **An LLM** on an OpenAI-compatible endpoint, with tool calls and structured
  outputs (JSON schema). Lancy's own guide covers vLLM on an NVIDIA DGX Spark:
  [LLM host](llm-host.md). Any other host serving such an endpoint works;
  the app reaches it by URL (`LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY`).
- **An app host** for everything else: the web front, the API, the ingest
  worker, OpenSearch, and the retrieval models (embedder, reranker, table
  reader). It needs one NVIDIA GPU; its size decides the layout.

## Choose the layout

| Layout | App host GPU | Where the retrieval models run | Guide |
|---|---|---|---|
| **Single host** | 40 GB or more (48 GB recommended) | all on the app host; the LLM host serves only the LLM | [layout-single-host.md](layout-single-host.md) |
| **20 GB GPU** | 20 GB (e.g. RTX 4000 Ada) | embedder and Docling on the app host; reranker and table reader on the LLM host | [layout-20gb-gpu.md](layout-20gb-gpu.md) |

Both use the same Compose files: the layout is chosen in the `.env` files
(`COMPOSE_PROFILES` and the models' URLs), not by different files. The
install itself is the same for both: [App host](app-host.md).

## What each part needs

| Part | Where | GPU memory | Used by |
|---|---|---|---|
| LLM (Qwen4-35B-A3B, NVFP4) | LLM host | ~75 GiB with its KV cache on the Spark | answers, agent loop, batch analysis |
| Embedder (Qwen3-Embedding-4B, bf16) | app host | ~10.7 GiB (7.6 GiB weights, 2 GiB KV cache, runtime) | every query, every ingest |
| Reranker (Qwen3-Reranker-4B, bf16) | app host or LLM host | ~10.5 GiB | every query |
| Table reader (PaddleOCR-VL) | app host or LLM host | ~7 GiB | ingest of PDFs |
| Docling's models (layout, OCR), in the worker | app host | ~3 GB | ingest |
| OpenSearch | app host | — (RAM: 12 GB heap, ~15–20 GB vectors and file cache) | every query, every ingest |

Every model runs at the precision the golden sets measured it at, so a
deployment gives the scores in [eval-plan.md](../eval-plan.md). Ingest and
queries run at the same time, so no model is unloaded while another works.
Model names and endpoints are settings: a larger GPU or another host needs no
other files.

## Layout of the app host

```
 Browser, DMS ──HTTPS──▶ Caddy :443 ─┬─ /api/* ─▶ api :8090 ──┬─▶ opensearch :9200
                                     │                        ├─▶ embedder :8000
                                     └─ /*     ─▶ frontend    ├─▶ reranker, table reader (here or on the LLM host)
                                                 :3000        │
                                                              │   worker (Docling): claims jobs from the API,
                                                              │   reads data/intake, writes the index
                                                              ▼
                                                        LLM (LLM_BASE_URL)
```

- Only Caddy publishes ports. OpenSearch, the models, the API and the
  frontend are reachable only on the Compose project's internal network.
- Caddy sends `/api/*` to the API and everything else to the Next.js server,
  under one origin: the session cookie stays first-party, and large pushes
  and streamed answers do not pass through Node.
- The worker talks to the API (it claims jobs and reports their end; the API
  is the only process on the app database), to OpenSearch and to the models.
- The API creates the OpenSearch index and its search pipelines when it
  starts: a new installation needs no setup step for them.

## Distribution

Lancy ships as this Git repository:

- **App host:** `git clone`, check out a release tag, `docker compose build`.
  The backend and frontend images are built on the host from
  `backend/Dockerfile` and `frontend/Dockerfile`; vLLM, OpenSearch and Caddy
  come from Docker Hub, pinned by version or digest.
- **LLM host:** nothing is built: upstream vLLM images.

Releases are tagged by release-please (`v0.8.0`, …; see the main
[README](../../README.md#releases)); an upgrade is a checkout of the next tag
([App host: upgrades](app-host.md#upgrades)). The build needs internet access
(Python and npm packages, Docling's models, the frontend's fonts) and takes
15–30 minutes the first time, mostly the CUDA build of PyTorch. Running needs
no internet access: every model loads from the local Hugging Face cache.

## Network and security

- **The LLM** checks an API key when one is set (`LLM_API_KEY` on both
  hosts). The reranker and the table reader check none: in the 20 GB layout,
  their ports on the LLM host are open to the app host only, by firewall
  ([LLM host: firewall](llm-host.md#firewall)).
- **TLS** ends at Caddy, with the company's certificate for an intranet name
  ([App host: certificate](app-host.md#certificate)).
- **OpenSearch** runs without its security plugin and publishes no port; only
  the API and the worker reach it.
- **Logins** go through the company directory (LDAPS) or an OpenID Connect
  provider; local accounts are for setting up only.
- **Telemetry** is off in every component (vLLM, Hugging Face, Next.js,
  Haystack).

## Backups

| What | Where | How |
|---|---|---|
| App database (users, KBs, conversations, answer records = audit trail, batch jobs) | `deploy/app/data/lancy.db` | stop the API, copy the file, start the API ([App host: backups](app-host.md#backups)) |
| Pushed originals | `deploy/app/data/intake/` | file backup |
| Search index | Docker volume `lancy_opensearch_data` | volume copy while OpenSearch is stopped; or rebuilt by pushing the documents again |
| Configuration | `deploy/app/.env`, `deploy/app/certs/`, `deploy/llm/.env` | file backup (contains secrets) |

The parse cache (`data/parsed/`) and the Hugging Face caches can be rebuilt
and need no backup.
