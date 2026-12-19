# Layout: app host with a 20 GB GPU

For an app host whose GPU cannot hold all retrieval models, such as an RTX
4000 Ada (20 GB). The embedder and Docling stay on the app host; the reranker
and the table reader run on the LLM host next to the LLM.

## Why the split

All retrieval models at the precision their scores were measured with need
about 31–32 GiB ([layout-single-host.md](layout-single-host.md)). On the RTX
4000 Ada this layout was planned for, about 4.6 GB were taken by other
processes when it was checked, which leaves about 15 GB. A DGX Spark serving
the LLM has room to spare: the LLM takes 62 % of its 121.7 GiB.

So the app host keeps what every query and every ingest needs locally, and
the reranker and the table reader move to the LLM host:

| App host GPU (20 GB) | |
|---|---|
| Embedder (bf16) | ~10.7 GiB (`EMBED_GPU_UTIL=0.55`) |
| Worker: Docling's models | ~3 GB |
| Other processes | ~4.6 GB (measured) |
| **Total** | **~18.3 GiB of 19.5** |

| LLM host (DGX Spark, 121.7 GiB) | Share |
|---|---|
| LLM (Qwen4-35B-A3B, NVFP4) | 0.62 = 75 GiB |
| Reranker (bf16) | 0.09 = 11 GiB |
| Table reader | 0.06 = 7.3 GiB (used only while ingesting) |
| Free | ~27 GiB for the system |

Every model keeps its measured precision. A rerank crosses the network once
per question: a few milliseconds on a LAN, against about a second for
reranking 50 passages and tens of seconds for the answer.

The alternative keeps the LLM host to the LLM: embedder and reranker in FP8
on the 20 GB card (about 5 GB each; the Ada generation supports FP8). FP8 is
not measured yet: it must be scored on the golden sets first, and the index
embedded at the precision it is queried with.

## Settings

On the LLM host, `deploy/llm/.env`:

```bash
COMPOSE_PROFILES=retrieval
```

The profile `retrieval` adds the services `reranker` (port 8002) and
`table-reader` (port 8003) to the LLM host's Compose project
([LLM host](llm-host.md)). Their weights go into its Hugging Face cache.
Neither checks an API key: open their ports to the app host only
([LLM host: firewall](llm-host.md#firewall)).

On the app host, `deploy/app/.env` (the second layout block of
[`.env.example`](../../deploy/app/.env.example)):

```bash
COMPOSE_PROFILES=
EMBED_GPU_UTIL=0.55
RERANK_URL=http://spark.corp.example:8002/v1/rerank
TABLE_VLM_BASE_URL=http://spark.corp.example:8003/v1
```

Before the install, check that the GPU has about 14 GB free:

```bash
nvidia-smi --query-gpu=memory.total,memory.used --format=csv
```

If less is free, the embedder does not start (`less than desired GPU memory
utilization`): stop what else uses the card, or lower `EMBED_GPU_UTIL` as far
as the embedder still fits (weights 7.6 GiB, KV cache 2 GiB, runtime).

## Install

The [LLM host](llm-host.md) first, with the profile `retrieval`, then the
[App host](app-host.md) with the settings above. An LLM host that already
serves an LLM of its own adds only the reranker and the table reader:
[LLM host: next to an LLM of your own](llm-host.md#next-to-an-llm-of-your-own).
