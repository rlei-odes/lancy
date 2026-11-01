# Backlog

Open work and open decisions for the 1.0 line. Feature scope and phases are in
[docs/feature-inventory.md](docs/feature-inventory.md); this file tracks what to
do next and what is still undecided.

## Open decisions

### Threadripper GPU type

Production placement is decided (see the production budget in
[docs/feature-inventory.md](docs/feature-inventory.md)): the Spark serves only
the LLM; embedder, reranker, Docling and NLI run on the Threadripper GPU (about
21–22 GB of 24 GB).

- [ ] Check the GPU model: FP8 support (Ada generation or newer) gives headroom
      if the 4B + 4B combination is too tight in practice.

### Vector dimensions and OpenSearch memory

k-NN vectors live in memory outside the OpenSearch heap. Raw size per chunk is
dimensions × 4 bytes: Qwen3-Embedding 0.6B / 4B / 8B produce 1024 / 2560 / 4096
dimensions, so one million chunks take 4 / 10 / 16 GB at fp32. Production
expects tens of thousands of documents, about 0.5–2.5 million chunks; with the 4B
embedder that is up to ~26 GB at fp32 or ~13 GB at fp16, against 64 GB of RAM.
Levers:
Qwen3-Embedding's Matryoshka dimensions (shorter vectors from the same model)
and OpenSearch k-NN quantization (fp16, byte, binary with on-disk mode).

- [ ] Measure fp16 vectors against fp32 on the golden sets; fp16 is the planned
      default
- [ ] Measure 2560 vs shorter Matryoshka dimensions, in case RAM gets tight

## P0 spike: verify before code depends on it

From [docs/build-vs-use.md](docs/build-vs-use.md):

- [x] Docling parses EML attachments recursively; otherwise port Lancy 0.x's
      email handling. **No** (Docling 2.145): its email backend converts headers
      and body; attachments appear at most as name labels (`list_attachments`),
      their content is never parsed. Lancy 0.x's attachment handling is ported:
      attachments split off with Python's `email` module, each converted by
      Docling as a child document with a parent pointer to the message.
- [x] Current Docling on the ISO 27001 Annex A table: cells complete or still
      truncated (Lancy 0.x measured truncation with Docling 2.112). **Still
      truncated** with Docling 2.145 (standard pipeline, no OCR, 15 Annex A
      pages in 39 s on CPU). Of the three private golden quotes on the
      document, the two long control texts are not in the output: their
      longest contiguous match is about a third of the quote, and all
      fragments together cover only 45 % and 67 %, so text is lost, not just
      split. Docling also logs 18 PDF cells dropped from one table grid. On
      top of that, HybridChunker's default table serialization separates 20
      reference cells that are contiguous in the Markdown export, 8 of them
      cells Docling split across rows. A serializer cannot restore lost text:
      this document goes into the parser comparison (Docling VLM pipeline
      first). Measurement scripts and outputs are in the private folder.
- [x] `AutoMergingRetriever` and `SentenceWindowRetriever`: which package in
      Haystack 3.x, and do they work with `OpenSearchDocumentStore`. Both are in
      `haystack-ai` core (`haystack.components.retrievers`) and only use the
      store's filter API. `SentenceWindowRetriever` works on our index with
      `source_id_meta_field` and `split_id_meta_field="chunk_index"`.
      `AutoMergingRetriever` needs parent documents with `__parent_id`,
      `__children_ids` and `__level`, which Haystack's own splitter produces
      from plain text; with Docling, Lancy writes the parent sections itself
      from the heading structure.
- [ ] Chunk metadata for neighbour expansion: `chunk_index` restarts per email
      attachment, so grouping by `doc` alone mixes message and attachment
      chunks, and grouping by `doc` + `attachment` skips message chunks (their
      `attachment` is null). Give every chunk a non-null part key.
- [ ] `LLMMetadataExtractor` for contextual blurbs: can it carry the document as
      a shared prefix for vLLM prefix caching; otherwise a small custom component
- [x] A Haystack ranker that speaks vLLM's `/v1/rerank` (Cohere or Jina ranker
      with a custom base URL); otherwise a small client component. `JinaRanker`
      (`jina-haystack`, httpx only) with `base_url` set to the full endpoint;
      vLLM returns the `results`, `model` and `usage` fields it reads. Async
      supported. The Cohere ranker would pull in the Cohere SDK.
- [x] vLLM serving Qwen3-Reranker in sequence-classification form on the Spark
      (ARM64): `hf-overrides` plus the reranker chat template shipped in the
      vLLM image; `/v1/rerank` scores a German query against German and English
      passages correctly
- [ ] The same on the Threadripper GPU
- [ ] OpenSearch semantic highlighter on German text
- [ ] OpenSearch RRF vs score normalization on our golden sets. DMS measured
      (see [docs/eval-plan.md](docs/eval-plan.md)): before reranking min-max
      leads on R@5 (0.73 vs 0.59), after reranking they are equal (R@10 0.88).
      RRF stays the default; SDS and the private set still to measure.

## Retrieval

- [ ] German decompounding: OpenSearch's `hyphenation_decompounder` needs a
      hyphenation grammar and a word list that it does not ship. The first runs
      use the built-in `german` analyzer (stemming, ß/ss folding); decompounding
      is added as a measured change.
- [ ] Qwen3-Embedding-8B against the 4B on all golden sets (quality ceiling)
- [ ] Ranking gap to Lancy 0.x + Gemma reranking on DMS (R@10 0.88 vs 0.93,
      nDCG@10 0.77 vs 0.91). Remaining misses are split hits in `table` and
      `metadata` (fact cut by a chunk boundary, e.g. a wide FMEA row) and
      `multi_hop` passages that are indexed intact but reranked below 10.
      Candidates: larger chunks or table rows kept whole, more rerank
      candidates than 50, a reranker instruction for this domain.

## Parsing and chunking

- [ ] Docling standard pipeline for every format: PDF with text layer, DOCX,
      XLSX, EML. It provides the structure (sections, tables, lists) and per
      element the page and bounding box the citation viewer needs.
- [ ] Table serializer of our own, built from Docling's cell data rather than
      its Markdown export (the source of Lancy 0.x's padding and duplicated
      merged cells): header row repeated when a table is split, full-width rows
      promoted to headings.
- [ ] Chunking with Docling's `HybridChunker`: chunks follow the structure,
      carry their heading path and a pointer to the parent section. In place
      (`backend/src/lancy/parsing.py`, 512 tokens, tables as compact Markdown
      via a serializer provider) except the parent pointer.
- [ ] Parser comparison for hard PDFs (tables, scans, rotated slides), scored by
      the golden sets' `table` questions: first Docling standard vs Docling's
      VLM pipeline; PaddleOCR-VL only if both fail.
- [ ] Chunking strategy comparison: two or three settings (chunk size, table
      handling, with and without parent expansion) on all golden sets; keep the
      best.
- [ ] Ingest quality checks per document, results stored in the intake record
      so that problems are visible instead of silently lost:
  - text coverage: the chunks contain all text the parser produced
  - table cells counted against the source
  - garbled text detected: one character per line (rotated slides), unusual
    glyphs inside numbers (the `160ô000` case)
  - empty or oversized chunks flagged
- [ ] Parser upgrade check: script that chunks a fixed sample before and after
      an upgrade and diffs chunk counts, sizes and content hashes.

## Development environment

Code runs locally with hot reload; the heavy services run on the Spark.

- [x] Docker Compose for the Spark services:
      [deploy/spark/compose.yaml](deploy/spark/compose.yaml) with OpenSearch,
      vllm-embed, vllm-rerank, Langfuse (web, worker, Postgres, ClickHouse,
      Redis, MinIO). These rarely change, so they need no commit-push-pull
      cycle; the folder is copied to `~/lancy-next/spark/` on the Spark.

Spark memory with Gemma at 77.3 GB (about 49 GB available before the stack,
Lancy 0.x backend stopped). Measured as the drop in available memory, all
services idle:

| Service | Measured | Planned |
|---|---|---|
| Qwen3-Embedding-4B (2 GiB KV cache) | ~12 GB | — |
| Qwen3-Reranker-4B (2 GiB KV cache) | ~9 GB | ~10 GB |
| OpenSearch (6 GB heap, 8 GB limit) | ~7 GB | ~8 GB |
| Langfuse, all six containers | ~1 GB idle (limits total ~5 GB) | ~5 GB |
| Total | ~30 GB, ~19 GB left | |

Qwen3-Embedding-8B for the eval needs roughly 8 GB more than the 4B
(~16 GiB of weights); it replaces the 4B instance rather than running beside
it. Docling models (~3 GB) run on the dev machine for the dev corpora.

- [x] vLLM memory on unified memory: `--kv-cache-memory-bytes` sets the KV
      cache in absolute bytes and skips profiling; `--gpu-memory-utilization`
      (fraction of 121.69 GiB) still gates startup, and its default 0.92 fails
      next to Gemma. Both are set per instance (0.09 and 2 GiB); the KV cache
      must hold one request of `--max-model-len` (1.12 GiB for 8192 tokens on
      the 4B). `restart: on-failure:3`, so a config error does not reload the
      weights in a loop.
- [ ] Lancy 0.x backend and the new stack do not run on the Spark at the same
      time.
- [ ] Backend and frontend run locally against the Spark services
      (`OPENSEARCH_URL`, vLLM base URLs, Langfuse host in `.env`).
- [ ] Docling on the local CPU for the dev corpora (SDS, DMS); the ingest
      worker as a container on the Spark for the private corpus (509 files).
- [ ] Optional: edit directly on the Spark with VSCodium's "Open Remote – SSH"
      extension (Microsoft's Remote-SSH is not available in VSCodium).

## Eval

- [ ] New stack's P0 core scored on all three corpora against the Lancy 0.x
      baselines in [docs/eval-plan.md](docs/eval-plan.md). DMS done; SDS and
      the private set open.
- [x] Retrieval probe endpoint in the new stack returning ranked passages with
      document and text, so `score.py` reads its runs directly
      (`POST /api/v1/retrieve`, recorded by `eval/run_next.py`).
- [ ] Langfuse tracing of the probe and ingest through Haystack's integration
      (the stack runs; nothing sends traces yet).
