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

- [ ] Docling parses EML attachments recursively; otherwise port Lancy 0.x's
      email handling
- [ ] Current Docling on the ISO 27001 Annex A table: cells complete or still
      truncated (Lancy 0.x measured truncation with Docling 2.112)
- [ ] `AutoMergingRetriever` and `SentenceWindowRetriever`: which package in
      Haystack 3.x, and do they work with `OpenSearchDocumentStore`
- [ ] `LLMMetadataExtractor` for contextual blurbs: can it carry the document as
      a shared prefix for vLLM prefix caching; otherwise a small custom component
- [ ] A Haystack ranker that speaks vLLM's `/v1/rerank` (Cohere or Jina ranker
      with a custom base URL); otherwise a small client component
- [ ] vLLM serving Qwen3-Reranker in sequence-classification form on the
      Threadripper GPU and on the Spark (ARM64)
- [ ] OpenSearch semantic highlighter on German text
- [ ] OpenSearch RRF vs score normalization on our golden sets

## Parsing and chunking

- [ ] Docling standard pipeline for every format: PDF with text layer, DOCX,
      XLSX, EML. It provides the structure (sections, tables, lists) and per
      element the page and bounding box the citation viewer needs.
- [ ] Table serializer of our own, built from Docling's cell data rather than
      its Markdown export (the source of Lancy 0.x's padding and duplicated
      merged cells): header row repeated when a table is split, full-width rows
      promoted to headings.
- [ ] Chunking with Docling's `HybridChunker`: chunks follow the structure,
      carry their heading path and a pointer to the parent section.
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

- [ ] Docker Compose for the Spark services: OpenSearch, vllm-embed,
      vllm-rerank, Langfuse (web, worker, Postgres, ClickHouse, Redis, MinIO).
      These rarely change, so they need no commit-push-pull cycle.

Spark memory budget with Gemma at 77.3 GB (about 50 GB free, Lancy 0.x backend
stopped):

| Service | Approx. memory |
|---|---|
| Qwen3-Embedding-8B (quality ceiling for the eval) | ~18 GB |
| Qwen3-Reranker-4B | ~10 GB |
| OpenSearch | ~8 GB |
| Langfuse | ~5 GB |
| Docling models | ~3 GB |
| Total | ~44 GB |

- [ ] vLLM's `--gpu-memory-utilization` is a fraction of the Spark's whole
      unified memory: about 0.14 for the 8B embedder and 0.08 for the 4B
      reranker. Without it the first instance takes all free memory.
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
      baselines in [docs/eval-plan.md](docs/eval-plan.md).
- [ ] Retrieval probe endpoint in the new stack returning ranked passages with
      document and text, so `score.py` reads its runs directly.
