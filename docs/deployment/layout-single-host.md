# Layout: single host

Everything but the LLM on one app host: the web front, the API, the worker,
OpenSearch, the embedder, the reranker and the table reader. The LLM host
serves only the LLM.

## How much GPU memory

| On the app host's GPU | Memory |
|---|---|
| Embedder (Qwen3-Embedding-4B, bf16) | ~10.7 GiB |
| Reranker (Qwen3-Reranker-4B, bf16) | ~10.5 GiB |
| Table reader (PaddleOCR-VL) | ~7 GiB |
| Docling's models in the worker | ~3 GB |
| **Total** | **~31–32 GiB** |

So: **40 GB at least, 48 GB recommended** (RTX 6000 Ada, L40S, A6000), with
the card free of other work. A 32 GB card does not hold it: the three vLLM
instances each need their share free at startup, and the worker's models
load on top while documents are parsed.

vLLM's `--gpu-memory-utilization` is a fraction of the whole card, so the
shares depend on its size:

| Card | `EMBED_GPU_UTIL` | `RERANK_GPU_UTIL` | `TABLE_READER_GPU_UTIL` | Left for Docling and other processes |
|---|---|---|---|---|
| 48 GB | 0.24 | 0.23 | 0.16 | ~17 GiB |
| 40 GB | 0.27 | 0.27 | 0.18 | ~10 GiB |

RAM and disk are as for every app host: 64 GB RAM, about 200 GB of disk
([App host: prerequisites](app-host.md#prerequisites)).

## Settings

On the app host, `deploy/app/.env` (the first layout block of
[`.env.example`](../../deploy/app/.env.example)):

```bash
COMPOSE_PROFILES=local-models
EMBED_GPU_UTIL=0.24
RERANK_GPU_UTIL=0.23
TABLE_READER_GPU_UTIL=0.16
RERANK_URL=http://reranker:8000/v1/rerank
TABLE_VLM_BASE_URL=http://table-reader:8000/v1
```

The profile `local-models` adds the services `reranker` and `table-reader`
to the app host's Compose project. They start one after another, after the
embedder (`depends_on: service_healthy`), because vLLM checks at startup that
its share of the GPU is free.

On the LLM host, `deploy/llm/.env` keeps `COMPOSE_PROFILES` empty: the LLM
only ([LLM host](llm-host.md)).

The reranker's and the table reader's weights go into the app host's
Hugging Face cache next to the embedder's
([App host: weights](app-host.md#3-weights)).

## Install

The [App host](app-host.md) guide, with the settings above. After the start,
`docker compose ps` lists `reranker` and `table-reader` as well, and
`nvidia-smi` shows about 30 GiB taken by the three vLLM processes.
