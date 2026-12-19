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

## Less GPU memory than a layout needs

Where neither layout fits (a 24 GB card for a single host, a 16 GB card),
memory can be traded for quality or speed. The steps below are ordered from
no quality change to the most; each saving is per model, and the totals
start from the single host's ~31.5 GiB.

| Step | Change | Saves | What it costs |
|---|---|---|---|
| 1. KV caches to their minimum | `EMBED_KV_BYTES=1200M` (one request of 8192 tokens needs 1.12 GiB), `RERANK_KV_BYTES=750M` (4096 tokens: ~0.56 GiB) | ~2 GiB | nothing in quality; fewer requests in flight at once, so ingest batches and simultaneous searches queue sooner |
| 2. Reranker in FP8 | add `--quantization=fp8` to the reranker's `command` | ~3.7 GiB (weights 7.6 → ~3.9 GiB) | not measured; the reranker can be swapped back at any time, nothing to re-index |
| 3. Embedder in FP8 | add `--quantization=fp8` to the embedder's `command` | ~3.7 GiB | not measured; the index must be embedded with the same precision it is queried with, so this means a full re-embed (push the documents again into a new index) |
| 4. Table reader off | `TABLE_VLM=false`, no `table-reader` service | ~7 GiB | tables are read by Docling's TableFormer instead: equal on clean tables, weaker on hard ones (measured: 6–7 of 9 golden quotes on the hardest private table PDFs against 8 of 9) |
| 5. Docling on the CPU | remove the worker's GPU reservation (`deploy:`) | ~3 GB | ingest several times slower (layout detection on the CPU); search unaffected |
| 6. Smaller models | Qwen3-Embedding-0.6B or Qwen3-Reranker-0.6B (bf16, ~1.1 GiB weights) | ~6.5 GiB each | not measured, and expected to be clearly weaker; the 0.6B embedder has 1024 dimensions (`EMBED_DIM`), so a new index |

Examples, from the single host's ~31.5 GiB:

| GPU | Steps | Needs |
|---|---|---|
| 32 GB | 1, 2 | ~26 GiB |
| 24 GB | 1, 2, 3 | ~22 GiB (tight; with 4 instead of 3: ~19 GiB) |
| 16 GB | 1, 2, 3, 4 | ~15 GiB (tight; with 5 as well: ~12 GiB) |

FP8 runs natively on Ada, Hopper and Blackwell GPUs; on Ampere vLLM keeps
the weights in FP8 and computes in 16 bits, which saves the same memory.

Any of steps 2, 3 and 6 is a retrieval change: score it on the golden sets
before relying on it, as every such change in Lancy is
([eval-plan.md](../eval-plan.md); `eval/score.py` with the runs before and
after). Step 4 is measured.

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

Lancy ships as images and Compose files:

- **App host:** `ghcr.io/rlei-odes/lancy-backend` and
  `ghcr.io/rlei-odes/lancy-frontend`, public, for `linux/amd64` and
  `linux/arm64`; four files from a release tag of this repository
  (`compose.yaml`, `Caddyfile`, `.env.example`, the reranker's template),
  fetched with `curl`: no clone needed.
  vLLM, OpenSearch and Caddy come from Docker Hub, pinned by version or
  digest.
- **LLM host:** upstream vLLM images.

Each release (`v0.8.0`, …, tagged by release-please; see
[Development](../development.md#releases)) publishes the images as `0.8.0`,
`0.8` and `latest`, with an SBOM and build provenance, signed keyless with
cosign. An installation follows a minor version (`LANCY_VERSION=0.8`) and
receives its patches with `docker compose pull`
([App host: upgrades](app-host.md#upgrades)). `docker compose build` in a
clone builds the images from the source. Running needs no internet access: Docling's
models are in the backend image, every other model loads from the local
Hugging Face cache.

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
| App database (users, KBs, conversations, answer records = audit trail, batch jobs) | `app/data/lancy.db` | stop the API, copy the file, start the API ([App host: backups](app-host.md#backups)) |
| Pushed originals | `app/data/intake/` | file backup |
| Search index | Docker volume `lancy_opensearch_data` | volume copy while OpenSearch is stopped; or rebuilt by pushing the documents again |
| Configuration | `app/.env`, `app/certs/` (app host), `llm/.env` (LLM host) | file backup (contains secrets) |

The parse cache (`data/parsed/`) and the Hugging Face caches can be rebuilt
and need no backup.
