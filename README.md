# Lancy (next)

Working folder for the next generation of Lancy: a RAG system built on Haystack 3,
OpenSearch, Turso and vLLM, aimed at retrieval quality on regulated
manufacturing documents (8D reports, specifications, SOPs) sourced from a DMS.

The eval tools run in their own environment:
`uv venv .venv && uv pip install -r eval/requirements.txt`.

The backend runs locally against the services on the Spark
([deploy/spark/](deploy/spark/)):

```
cd backend && uv sync --extra cpu      # dev machine without NVIDIA GPU; images use --extra cuda
.venv/bin/python -m lancy.ingest --corpus-root ../eval/corpus --subset dms --kb dms2 --reset
.venv/bin/uvicorn lancy.api:app --port 8090 --reload
```

`POST /api/v1/answer` answers a question from a KB (`{"question": …, "kb": …}`):
claims, each cited by source handle and verbatim quote, a status (answered,
partial, insufficient evidence) and the passages shown to the LLM (Gemma on the
Spark, `LLM_BASE_URL`).
Pushed documents (the DMS intake, `PUT /api/v1/kbs/{kb}/documents/{doc_id}/revisions/{revision}/versions/{version}`)
are indexed by the ingest worker. The API is the only process on the app
database (`data/lancy.db`; Turso locks the file per process), so the worker
claims its jobs through the API's internal endpoints, with a shared token:

```
WORKER_TOKEN=… .venv/bin/uvicorn lancy.api:app --port 8090
WORKER_TOKEN=… API_URL=http://localhost:8090 .venv/bin/python -m lancy.worker
```

The worker reads pushed files from the intake folder (`INTAKE_DIR`), so it runs
on the API's host or shares that folder.
`GET /api/v1/answers/{id}` returns the record of an answer.
`POST /api/v1/retrieve` is the Retrieval Probe (also used by `eval/run_next.py`);
`GET /api/v1/kbs/{kb}/stats` gives chunk counts and the token distribution of a
KB.

The private corpus is ingested on the Spark by the `ingest` service, from a
copy of `backend/` at `~/lancy-next/backend`:

```
cd ~/lancy-next/spark
docker compose run --rm --build ingest --corpus-root /corpus --subset . --kb wb --reset
```

PDFs are read with pypdfium2, and their table cells by PaddleOCR-VL
(`vllm-ocr` on the Spark) instead of TableFormer, so every ingest needs that
instance; `TABLE_VLM=false` falls back to TableFormer.

## Name

The product stays **Lancy**. This code base becomes the `lancy` repository and
starts at version 1.0. The current code base continues as Lancy 0.x and is
renamed `lancy-classic` when the new one takes over. Until then this folder is
called `lancy-next`.

## Contents

| Path | What |
|---|---|
| [docs/feature-inventory.md](docs/feature-inventory.md) | Every capability: carried over, reworked, new or dropped, with phase |
| [docs/eval-plan.md](docs/eval-plan.md) | Golden set format, metrics, corpora, comparison with Lancy 0.x |
| [docs/build-vs-use.md](docs/build-vs-use.md) | What each component provides, what Lancy builds, deployment |
| [BACKLOG.md](BACKLOG.md) | Next steps, open decisions, items to verify |
| `backend/` | Backend (Python, Haystack): ingest and retrieval |
| `deploy/spark/` | Docker Compose for the development services on the Spark (OpenSearch, vLLM embedder, reranker and table reader, Langfuse); `.env.example` documents the memory settings |
| `eval/golden/` | Golden question sets |
| `eval/corpus/` | Corpora that may be shared (synthetic, or reuse-permitted), with manifests |
| `eval/corpus_src/dms/` | Sources of the synthetic DMS corpus: `facts.yaml` plus one file per document |
| `eval/render_dms.py` | Renders the DMS sources into PDF, DOCX, XLSX, EML and scanned PDF |
| `eval/doctext.py` | Plain text of a corpus document, per format |
| `eval/check_labels.py` | Verifies that every evidence quote occurs in its document and every golden answer contains its key facts |
| `eval/score.py` | Scores retrieval runs against a golden set |
| `eval/run_lancy.py` | Lancy 0.x adapter: builds an eval KB, records Retrieval Probe runs |
| `eval/run_next.py` | New-stack adapter: records Retrieval Probe runs of the backend |
| `eval/run_answers.py` | Records the backend's answers for a golden set |
| `eval/score_answers.py` | Scores answer runs without a judge (abstention, key facts, cited evidence, quotes); writes a review file |
| `eval/runs/` | Recorded runs |

Private documents and their golden sets never enter this folder; see the eval
plan.
