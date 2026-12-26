# Build vs Use

Which capabilities the new Lancy takes from its components, and which it builds
itself. The rule: when a component already does something, Lancy configures it
and does not build it. Lancy builds only what no component covers. Every "build"
entry says why.

Component versions referred to: Haystack 3.x, OpenSearch 3.x, Docling 2.x,
vLLM (current), Langfuse (self-hosted, MIT core), Turso. Entries marked
*verify* are documented features not yet tried on our stack. They are checked in
the P0 spike before code depends on them.

## What goes away from Lancy 0.x

Lancy 0.x carries about 16,500 lines of backend code (app plus
conversational-toolkit). About 6,000–7,000 of them are infrastructure the new
components provide:

| Lancy 0.x code | Lines | Replaced by |
|---|---|---|
| BM25 retriever, per-language stemming, query analysis, keyword-search debug recording | ~1,400 | OpenSearch BM25 with language analyzers; OpenSearch highlighting; traces |
| LLM reranking with prompt budgets | (in the above) | Qwen3-Reranker as a cross-encoder, served by vLLM |
| Vector stores (ChromaDB, pgvector), embedding backends, LLM backends | ~1,700 | OpenSearch document store; vLLM embeddings and chat through OpenAI-compatible Haystack components |
| PDF and email chunkers, table compaction, token splitting | ~650 | Docling conversion and HybridChunker |
| KB pool with embedding-conflict handling, KB statistics sidecar, LLM debug log | ~700 | One OpenSearch cluster for all KBs; aggregations; traces |
| Backend factories, RRF fusion, retrieval orchestration (parts of `feature0_baseline_rag.py`, `rag.py`, `ingestion.py`) | ~1,500–2,500 | Haystack pipelines; OpenSearch hybrid search |

What remains Lancy's own is product logic: DMS intake, KBs and permissions,
citations, the eval harness, the UI.

## Per component

### Docling: parsing and structure

**Use:**
- Converters for PDF, DOCX, XLSX, PPTX, HTML, Markdown and email (EML, MSG
  listed as input formats). One document model for all formats.
- `DoclingDocument`: section hierarchy, tables as tables, pictures, and per item
  provenance (page number, bounding box, character span). The provenance is what
  the citation viewer needs to jump to and highlight a cited passage.
- `HybridChunker`: structure-aware chunking refined to the embedder's token
  limit, with the heading path of each chunk as metadata. It cuts at document
  items (paragraphs, list items, tables), splits an oversized item at sentence
  boundaries, merges consecutive small chunks under the same heading up to the
  limit, and repeats a table's header row when it splits the table. It does
  not merge across headings, so documents of many small sections (safety data
  sheets) stay at one chunk per section at any limit. This is the base of
  structure-aware chunking; Lancy does not write a chunker.
- Table structure model and OCR for pages without a text layer.
- Lossless JSON export: the parsed document is stored once and re-chunked
  without re-parsing when chunking parameters change.

**Configure:** HybridChunker's table serializer: its default writes each cell
as a "row, column = value" triplet, which pulls a row apart, so tables are
serialized as compact Markdown rows through a serializer provider (on the DMS
golden set R@10 0.61 → 0.80). The same serializer's `escape_html` is off:
its default writes "> 13" as "&gt; 13" into the indexed text, and escaping is
the renderer's job. Docling's `document_timeout` limits PDF conversion per file
(45 min by default); a file that hits it fails instead of being indexed in
part. Docling's models (layout, table structure, RapidOCR) are baked into the
backend image, so ingest downloads nothing at runtime. OCR engine for scanned
pages; table mode; which
formats go to a VLM backend if the parser comparison shows a gap on tables or
scans. Measured: page-level VLMs (granite-docling, LightOnOCR) give Markdown
without per-element boxes, and granite-docling failed on the safety data sheets;
Granite Vision for table regions takes minutes per document. PaddleOCR-VL on
vLLM, reading the table regions Docling's layout found, recovers the cells the
standard pipeline loses; it is the table reader (`TABLE_VLM`, see Build).
PDFs are read with Docling's pypdfium2 backend (`PDF_BACKEND`; docling-parse
leaves many glyphs undecoded on the private corpus: 1,733 U+FFFD against 31).

**Build:**
- a table-serialization policy if HybridChunker's table output fails the eval
  (Lancy 0.x hit duplicated merged cells, truncated cells and headings inside
  tables with Docling). Docling 2.145's standard pipeline still truncates long
  cells in dense tables (ISO 27001 Annex A: control texts partly missing from
  the output, cells dropped from the table grid with a warning), and
  HybridChunker's default table serialization separates cells that Docling
  split across rows. The first is a parser problem for the parser comparison;
  the second is what the own serializer addresses.
- the table reader (`lancy.tables`). Docling's standard pipeline loses text in
  dense tables in the step that places text-layer words into the cells
  TableFormer predicts. Docling has a plugin point for table-structure models
  (entry point group `docling`, `table_structure_engines`); its own VLM table
  model (Granite Vision) runs the model in-process through transformers, and
  none of its table models calls an OpenAI-compatible endpoint. Lancy's model
  plugs in there: it runs TableFormer, then sends each table region the layout
  model found to PaddleOCR-VL on vLLM ("Table Recognition:"), which returns the
  grid with its text as OTSL, parsed by Docling's own OTSL parser. Docling's
  page assembly then builds the table as usual, so its page and box come from
  the layout model; cells carry no boxes of their own. Three things are
  Lancy's:
  - Crops are rendered with pdfium. Docling's default backend draws its own
    page image, in which glyphs of fonts not embedded in the PDF are empty
    boxes; the model then reads nothing and repeats empty cells to its output
    limit.
  - Words come from the text layer where the VLM's differ: the VLM reads the
    grid and which text belongs to which cell, the text layer has the exact
    characters. The VLM joins words where a cell's text wraps, writes "gemäss"
    as "gemäß" and drops letters; a word with digits is only split or joined,
    never replaced, since the text layer itself can hold a wrong glyph.
  - The output limit per table follows the text-layer words in the region (512
    plus 16 tokens per word, at most 8192): a region with almost no text can
    send the model into a loop until the limit. A table the VLM does not
    finish keeps TableFormer's cells and is counted in the ingest report. An
    unreachable endpoint fails the document.
- EML attachments. Docling's email backend converts the message (headers, body,
  HTML parts) but lists attachments by name only and never parses their content.
  Lancy splits the attachments off with Python's `email` module and converts
  each through Docling as a child document with a parent pointer to the message.
  Every attachment chunk starts with one line naming the attachment and the
  message it came with, since a retrieved chunk is often seen without the
  message chunk. Images are kept by name until captioning (P1). A forwarded
  email (`message/rfc822`, often without a file name) is converted as one
  attachment, `message-<n>.eml`.

### OpenSearch: search engine

**Use:**
- BM25 with language analyzers (German, French, Italian, English), decompounding
  and normalization that folds ß and ss. Replaces Lancy 0.x's in-process BM25 and
  stemming.
- k-NN vector search on the same index.
- Hybrid query with server-side fusion: the score-ranker processor (RRF) or the
  normalization processor. OpenSearch's own docs report RRF about 4 % below
  score normalization on nDCG@10 across six BEIR sets; both are measured on our
  golden sets.
- Filters inside the query: KB, document type, status, language, date. Access
  control and metadata filters cost no extra code. In place: `lancy.filters`
  builds `terms` and `range` clauses (a year is a range) and the hybrid query
  puts them beside the KB filter in both sub-queries; the k-NN sub-query
  filters during the search (faiss), so a narrow filter still returns its
  `k` candidates.
- How each hit was found, for the Retrieval Probe. In place: the hybrid
  query names its sub-queries (`keyword`, `vector`), and every hit lists those
  that found it (`matched_queries`), at no cost. With the probe's `explain`,
  the search runs through the same pipeline plus the
  `hybrid_score_explanation` response processor (`lancy-minmax-explained`,
  `lancy-rrf-explained`) and with `explain=true`: per hit, each sub-query's
  raw score (BM25, vector similarity) and its fused share. The explanation
  costs the search about 50 ms on a small KB, so only the probe asks for it;
  naming the sub-queries leaves the ranking as it was (dms and sds golden
  sets, identical runs with and without reranking).
- Document search (`lancy.docsearch`): the hybrid search's reranked pool
  grouped into documents in Python, since collapsing does not combine with
  the hybrid query; a document ranks where its best passage ranks. Documents
  named by the query come from a plain query with `wildcard` on the path per
  word and a `term` on `doc_id`, collapsed on `doc` (one chunk per document,
  for its metadata), which works outside the hybrid query. The hybrid query
  cannot page deeper than its pool, so the search lists the top of the
  ranking, not every document that matches.
- Highlighting: lexical highlighting shows which words matched (Lancy 0.x
  computes this itself). In place for the probe: the explained search also
  highlights the content fields, and the marked words are the passage's
  keyword hits (`matched_terms`), as written in the text, stemmed forms
  included. The semantic highlighter (since 3.0) marks the
  sentences relevant to a query with a small model. *Verify* on German: the
  model was trained on public extractive-QA data, likely English.
- Aggregations: facets for the chunk browser and filter widgets, and KB
  analytics (chunk length histograms, chunks per document) computed on demand.
  Replaces the precomputed statistics sidecar. In place for the filters:
  `terms` per keyword field and a yearly `date_histogram` per date field,
  each counting documents (`cardinality` of `doc`) over current versions.
- `search_after` pagination for browsing large KBs.
- Index aliases: blue/green swap when the embedding model changes.
- `flat_object` fields for metadata the DMS pushes outside Lancy's fixed set:
  any number of keys in one mapping field, each still filterable by its path
  (`extra.plant.site`). Verified on OpenSearch 3.9: term filters on a key, a
  nested key, an array value and any key's value. Not usable: a terms
  aggregation on a key returns placeholder buckets (`java.lang.Object@…`) for
  the document's other keys, so the values a filter offers for an `extra` key
  come from the pushed metadata in the app database (only pushed documents
  carry `extra`); pinned by `tests/test_filters.py`.

**Configure:** analyzers per language field, the hybrid search pipeline, index
templates, aliases. The API creates the index (with the body the document
store would use on its first write) and the search pipelines as it starts, so
a fresh deployment reads an empty index before its first document. Keyword search runs one `cross_fields` query over two
fields, each indexed under every language analyzer: `content` (heading path and
chunk text, as displayed) and `doc_title` (the document's name: the DMS
title or a corpus manifest's, with the file name after it; else the file name,
underscores as spaces) with its own boost. `cross_fields` scores each term by its best field,
so a product name in both the text and the title counts once; summing the
fields would rank chunks that merely name the product above the one that
answers. BM25 `b = 0.6` on `content`, because chunk lengths vary from a line to
a full table, and one mention in a long table cell must still rank. Title and
`b` carry over from Lancy 0.x's keyword search. Aggregations on per-chunk
token counts give the KB statistics (`/api/v1/kbs/{kb}/stats`).

**Not used:** the rerank processor (it needs the model inside ML Commons;
reranking runs on vLLM next to the other models instead), and document-level
security (see Permissions).

### vLLM: model serving

**Use:**
- OpenAI-compatible chat for the LLM (Qwen4-35B-A3B), with tool calling for the agent loop.
- Structured outputs with a JSON schema per request. The citation field becomes
  an enum of the handles issued for that answer, so an invalid citation cannot
  be generated.
- Automatic prefix caching: contextual blurbs for all chunks of a document share
  the document as prefix and are cheap. Prompts put static content first. In
  place for chats scoped to documents read whole: the documents come first
  in the answer's prompt, so a follow-up reuses them. Measured on the Spark:
  Qwen4 reads about 4,200 tokens per second (23k tokens in 5.8 s, 100k in
  23.4 s before the first token); with the prefix cached, 0.3 to 0.5 s.
- Pooling models on the Threadripper GPU: embeddings via `/v1/embeddings`,
  reranking via `/v1/rerank` (Cohere/Jina-compatible) for Qwen3-Reranker in its
  sequence-classification form. One serving stack for every model.

**Configure:** one vLLM instance per model with a GPU memory share, served model
names, the Qwen3-Reranker conversion overrides. On the Spark's unified memory
each instance sets its KV cache in absolute bytes (`--kv-cache-memory-bytes`)
plus a `--gpu-memory-utilization` share small enough to pass vLLM's startup
check. Qwen3-Reranker runs in sequence-classification form via `hf-overrides`
and a reranker chat template: the one shipped in the vLLM image, with an
instruction for this domain instead of "Given a web search query"
(`deploy/app/qwen3_reranker.jinja`). Verified on the Spark (ARM64), not yet on
the Threadripper. vLLM rejects an input over `--max-model-len` instead of
truncating it, so every chunk is reranked whole. PaddleOCR-VL (0.9B, the table
reader) runs as its own instance on vLLM's own PaddleOCR-VL support (the
checkpoint's code does not load with transformers 5), prefix caching and the multimodal processor cache
off (every request is a new image), and 1 GiB of KV cache (about 18 KiB per
token, so several 16k-token requests fit). It is needed only while ingesting.

**Build:** the per-model capability profile (context length, tool calling,
structured output) as configuration, read by Lancy's thin client.

### Haystack: orchestration

**Use:**
- Pipelines for indexing (convert → chunk → enrich → embed → write) and querying.
- `OpenSearchDocumentStore` with Lancy's index mapping (one text field per
  language analyzer, the k-NN vector, DMS metadata).
- OpenAI-compatible embedder and chat generator components pointed at vLLM.
- `Agent` with tools, hooks to control the loop (step budget, stop on
  sufficiency) and run introspection (Haystack 3). The agent loop is Haystack's;
  Lancy writes the tools.
- `AutoMergingRetriever` with hierarchical documents: returns the parent section
  when enough of its children match. `SentenceWindowRetriever`: adds neighbouring
  chunks. Both cover "expand to the surrounding section" and neighbour expansion
  from the Lancy 0.x backlog. Both live in `haystack-ai` core and work on
  `OpenSearchDocumentStore` through its filter API.
- `JinaRanker` (`jina-haystack`) pointed at vLLM's `/v1/rerank`, which serves
  the Jina request and response format. Lancy subclasses it (`VllmRanker`) for
  two things it lacks: a request timeout (its client uses httpx's 5 s default)
  and raising on HTTP errors. It also sends the instruction the reranker
  judges by (`RERANK_INSTRUCTION`, or the KB's own) inside the query, in
  Qwen3-Reranker's prompt lines, since vLLM's `/v1/rerank` has no field for
  it; the chat template passes such a query through. The subclass also
  prepends the document title to each candidate it sends, so the reranker can
  tell apart documents with identical sections.
- `LLMMetadataExtractor`: candidate for contextual blurbs (one LLM call per
  chunk with the document as context). *Verify* it can carry the document prefix
  for prefix caching; otherwise a small custom component.
- `OpenAIChatGenerator` pointed at vLLM for answers; it passes a JSON-schema
  `response_format` per call, which vLLM enforces with xgrammar. No retries:
  a retry would repeat a long generation, so a failure surfaces instead.
  For the chat the answer is streamed (`streaming_callback`, with
  `stream_options.include_usage` for the token counts); xgrammar enforces the
  schema while streaming too, and Lancy reads each claim out of the growing
  JSON as soon as it closes (`answer.ClaimStream`). Lancy subclasses it
  (`answer.VllmChatGenerator`) at the chunk conversion Haystack names as the
  extension point for this: vLLM streams a thinking model's reasoning in the
  delta's `reasoning` field, outside the OpenAI schema, which the generator
  leaves out of its chunks; the subclass passes it on as the chunk's
  reasoning. With `stream_options.continuous_usage_stats` (vLLM) every chunk
  carries the tokens generated so far, so the chat shows the model reading
  the prompt, thinking (its tokens counted) and writing as they happen, and
  the answer keeps each phase's time.
- `ChatPromptBuilder` with Jinja templates for all prompts.
- Tracing through the OpenTelemetry or Langfuse integration: every component run
  becomes a span.
- Hayhooks: serves a pipeline as REST, MCP or OpenAI-compatible endpoint. Covers
  Lancy 0.x's `/v1/chat/completions` for n8n and other clients (P2).

**Configure:** `HAYSTACK_TELEMETRY_ENABLED=False`, set by the `lancy` package
before Haystack is imported: Haystack sends usage telemetry by default, and the
deployment allows no outbound traffic.

**Build:**
- the agent's tools (`search`, `exact_search`, `read_document`, `expand`) as thin
  wrappers over OpenSearch queries.
- the hybrid retriever: `OpenSearchHybridRetriever` sends BM25 and k-NN as two
  requests and fuses them client-side with a `DocumentJoiner`. Lancy issues one
  OpenSearch `hybrid` query through a search pipeline instead, so fusion (RRF or
  score normalization) runs in OpenSearch and the KB filter sits inside both
  sub-queries. A small Haystack component over the async OpenSearch client.

### Langfuse: development and evaluation

Langfuse runs in development and evaluation on the Spark, not in production.
Its weight (web, worker, Postgres, ClickHouse, Redis, S3-compatible storage)
pays off where traces are read every day: while building and tuning.

**Use (development and eval):**
- Every LLM call with its raw input and output, every retrieval step with its
  results, latency and tokens per call, through Haystack's tracing integration.
- Datasets and experiment runs: golden sets and eval runs stored next to traces.
- LLM-as-judge evaluators for generation metrics, calibrated against human
  labels before they gate anything.
- Annotation queues: failed answers from test users reviewed and promoted into
  the golden set.

All of this is in the MIT-licensed self-hosted version. Retrieval metrics stay
in Lancy's scorer: its span labels are chunker-independent, which Langfuse's and
Haystack's evaluators are not.

**Production:** troubleshooting runs on Lancy's own answer records (see below).
Haystack's tracing stays pluggable: a deployment that has an OpenTelemetry
backend can send traces there without code changes.

### Answer records: production troubleshooting

The audit trail that a regulated environment requires already records, per
answer, the user, the question, the retrieved and cited chunks with their
document revisions, the model and the prompt version. Lancy extends that record
instead of running a trace stack in production:

- timings and token counts per step, for performance statistics
- the keyword and vector hits per search, for retrieval troubleshooting
- raw LLM input and output, stored only while the admin's debug switch is on
- feedback (thumbs, citation clicks, "no answer" events)

The admin UI reads these records. Lancy 0.x has the equivalents (LLM debug mode,
keyword-search debug recording, statistics) to port. Failed answers are exported
to the development environment for annotation.

### FastAPI and Next.js: API and frontend

**Configure:** telemetry off in code. FastAPI's built-in OpenTelemetry
instrumentation (spans, metrics, exception logs; exporters from `OTEL_*`
variables) is switched off where the app is created (`lancy.api`); Next.js's
usage telemetry by `NEXT_TELEMETRY_DISABLED=1` in every `npm` script. The
deployment allows no outbound traffic.

### Turso: application data

**Use:** embedded SQLite-compatible database for users, groups, KBs and their
permissions, conversations, DMS intake records, audit records, batch jobs.
Concurrent reads with one writer at a time (WAL) cover this write volume.

Concurrent writes (`BEGIN CONCURRENT`, MVCC) are switched off: they are an
early preview on Turso Cloud, and Turso's own repository marks the embedded MVCC
mode as work in progress. Turso runs in WAL mode; MVCC can be switched on once it
is declared stable.

**Configure:** `pyturso` (Turso's embedded engine for Python, wheels for
`linux/arm64` and `linux/amd64`). Verified: WAL is its default, readers on
other connections see the committed state while a writer works, JSON
functions are there, and the file opens with the standard `sqlite3` tools
(backups, inspection). A connection is not shared across threads
(`threadsafety` 1), so every blocking call opens its own in a worker thread
(`lancy.db`). A second writer fails at once with "database is locked" unless
the connection sets `busy_timeout`; every connection sets it, so concurrent
writes (requests, the batch runner, retention) wait their turn. API tokens
record their last use to five minutes, not on every request. One process owns the file: while it holds a connection, Turso
refuses connections from any other process, so the API is the only process on
the app database. In use: answer records, intake records and the intake queue,
accounts and their groups, sessions, the KB registry with its groups, service
tokens, conversations (a conversation's turns are its answer records), the
event log (logins and ingestion results; the login limit counts from it), API
tokens and their KBs, the LLM-debug switch, the retention policy. Retention
deletes rows; the freed pages are reused, so the file stops growing but does
not shrink (Turso's VACUUM is behind an experimental flag).

## What Lancy builds, and why

| Lancy builds | Why no component covers it |
|---|---|
| DMS intake API: push endpoints, document identity, revisions and supersede rules, per-document status, metadata queries | Product logic of this deployment; components see documents, not DMS revisions. In place (`lancy.intake`, `lancy.worker`): one push per document version (DMS ID + revision + version), a queue in Turso taken by the ingest worker, the highest revision and version that is not invalid is current, other versions' chunks flagged superseded and left out of search by default, invalid and delete (tombstones kept), links between documents, a fixed metadata set plus `extra` as pushed |
| Metadata filters per KB | Which fields a KB offers, which a push must carry, and that a conversation keeps its filter are product rules; OpenSearch filters and counts. In place (`lancy.filters`): the KB's choice in Turso, a request's filter checked against it (422 for any other field), clauses beside the KB filter, values from aggregations (from the pushed metadata for `extra` keys, see OpenSearch). Existing chunks get their metadata without parsing or embedding again (`lancy.metadata`, `update_by_query` per part) |
| KBs, groups and permissions; the KB filter on every query | Per-KB access with groups from the IdP is application logic. OpenSearch document-level security needs the user's identity at OpenSearch; Lancy queries as a service account, so the filter is added by Lancy and tested with restricted golden queries. In place (`lancy.kbs`, `lancy.search`): the readable KBs as a `terms` filter inside both sub-queries of the hybrid query, so another KB's chunk is never a candidate; a search without KBs is refused; `eval/check_access.py` |
| Chunk handles, citation mapping, quote verification | The handle scheme and its mapping back to stable chunk IDs is Lancy's design; vLLM only enforces the schema. In place (`lancy.answer`, `POST /api/v1/answer`): handles S1… in rank order, a JSON schema per request whose citation field is an enum of those handles, quotes matched against the cited passage on letters and digits only (the model rewrites the punctuation of table rows and writes Swiss spelling, also inside quotes); a source from a superseded or invalid version carries its revision and status, and its citations are marked by the server |
| Citation verifier orchestration | The NLI model is served (vLLM or in-process); deciding to regenerate or flag a claim is Lancy's |
| Streamed progress of an answer | The transport is FastAPI's (`EventSourceResponse`, with keep-alive pings; Lancy adds `Cache-Control: no-transform`, since compressing proxies, Next.js's among them, otherwise gzip the stream and hold it back until it ends); the events are Lancy's: each search as it starts and returns, the agent's closing check, the passages the answer is written from, each claim as generated, then the whole answer. The searches are reported by the tool functions themselves, which run the search, rather than read back from Haystack's `streaming_callback`, which would only repeat the tool call. The answer runs to the end and is recorded when the client leaves |
| Agent tools | Thin wrappers; the loop is Haystack's, and a repeated query ends it through a `before_tool` hook (`stop_run`). In place (`lancy.agent`): `search` (the request's KB and filter, bound by the server) and `done` (the LLM's check of the question's parts with a source each, an exit condition of Haystack's `Agent`); every turn is a tool call (`tool_choice: required`), since Gemma otherwise answers instead of searching; a repeated query is refused and counted; the answer is written by `lancy.answer` over the evidence pool |
| Ingest sanitization | Unicode normalization and hidden-text removal on Docling's output, a few dozen lines. In place: NFC and control characters removed when a document is chunked (the parse cache keeps Docling's output); private-use glyphs and U+FFFD counted per document in the ingest report |
| Table reader | A Docling table-structure plugin calling PaddleOCR-VL on vLLM; Docling's own VLM table model runs in-process only. See Docling above |
| One file under several document IDs | Each document is indexed under its own name and metadata; `search.collapse` shows identical passages once after the hybrid search (the best-ranked one, the others in `also_in`, named in the prompt). OpenSearch's field collapsing does not combine with the hybrid query's score fusion, and the reranker would otherwise spend candidates on repeats |
| Re-indexing and chunk replacement | No component knows that a DMS version's chunks belong together or which parser produced them. `lancy.ingest.index_file` replaces a document's chunks (new ones written, old ones not among them removed, a failed write taken back); each version records its ingest profile (`lancy.parsing.profile`), and stale ones are queued again from their stored files (`intake.queue_reindex`) |
| Ingest quality checks | Docling reports a conversion's status, not what its chunker and serializers leave out or what a font decoded wrongly. `lancy.quality` compares a document's parse with its chunks after chunking (text and table cells in no chunk, garbled characters, chunk sizes) and keeps the result on the pushed version; thresholds in eval-plan |
| Batch analysis | Lancy's: the questions as a JSON schema (vLLM's structured output decodes it), the document's chunks in reading order as the context, one runner in the API process working through jobs kept in Turso. Lengths are counted by vLLM's `/tokenize` with the prompt as sent, which also reports the model's context length, so no context setting is needed; a document longer than that is read in parts and the part answers are combined by one more call, since an answer from a truncated document would read as one from all of it. Each answer's quote is checked like an answer citation. Direct mode sends one instruction with the same document text and keeps the reply as Markdown, with no schema and no quote; it is never read in parts, as a rewrite of one part is not one of the document, so a document needs room in the context for a reply as long as itself (plus the reasoning of a thinking model) or is skipped. The reply is streamed, so `LLM_TIMEOUT_S` bounds the wait between chunks rather than a long rewrite as a whole |
| Answer records (audit trail plus troubleshooting data) | Regulated environment: who asked what, which document revisions were shown and cited. Extended with timings, search hits, feedback and switchable raw LLM I/O, they replace a production trace stack. In place (`lancy.records`): question, KB, conversation, language, status, claims, every passage shown with its text, title and headings, whether superseded versions were searched, model, prompt version, timings, token counts; user, document revisions, feedback and raw LLM I/O follow with their features |
| Eval harness | Chunker-independent span labels; see [eval-plan.md](eval-plan.md) |
| UI, including the citation viewer | Custom by design; it renders the document and highlights from Docling's provenance. PDFs through `pdfjs-dist` (Mozilla's renderer, the browser standard; used directly, without a React wrapper): pages drawn on canvas as they scroll into view, an SVG overlay for the chunk's boxes (stored per chunk at ingest as page fractions, `boxes`, not indexed) and the quote's marks. Docling's boxes are per item (a paragraph, a table), so the quote inside an item is found in the page's text layer, normalized as `lancy.answer.quote_found` normalizes, and the occurrence inside the chunk's boxes wins; its width within a text run is estimated by character share. pdf.js's own text layer (`TextLayer`) lies over the canvas, so the page's text can be selected and copied; it is laid out in PDF points times a CSS scale the page sets from its width. Other formats, and PDFs on request, are shown as Docling parsed them: the cached `DoclingDocument` walked in reading order (`lancy.structure`) and rendered as blocks; each chunk stores the `self_ref`s of its Docling items (`refs`), which frame the passage, and the quote is found across the passage's text units (paragraphs, list items, table cells) with the same normalization. The API reads the parse cache only and never parses, so the API host needs the ingest's parse cache. Markdown through `react-markdown` and `remark-gfm` (tables): claims with emphasis, passages with tables, lists and emphasis, raw HTML left as text; cited quotes are marked in the passage's source and become `<mark>` after parsing, so a highlight can span table cells |
| Authentication glue | OIDC/LDAP via existing libraries; Lancy maps IdP groups to KB permissions. In place (`lancy.auth`, `ldap3`): an LDAPS bind as the user (certificate always verified, `ldap://` refused, an empty password refused before it becomes an anonymous bind), the user name checked and escaped before it enters a DN or filter, direct groups from `memberOf`. Verified against lldap over LDAPS ([deploy/dev/ldap-test/](../deploy/dev/ldap-test/)): bind, groups, wrong and empty password, unknown user, a self-signed certificate refused without its CA file. ldap3 checks attribute names against the server's schema: the display-name attribute is `displayName` on AD, `cn` on lldap. OpenID Connect (`lancy.oidc`): the authorization code flow with PKCE as a confidential client, over `httpx`. The ID token's issuer, audience, expiry and nonce are checked; its signature is not, since the token comes straight from the token endpoint over a verified TLS connection in exchange for a code bound to the client's secret and the login's PKCE verifier, which OpenID Connect Core 1.0, 3.1.3.7 (6) allows in place of the signature. That keeps a JWT and crypto library out of the backend; the issuer must be https. A login's state is bound to the browser that started it (an HttpOnly cookie) and consumed once, against login CSRF. Verified against Keycloak ([deploy/dev/idp-test/](../deploy/dev/idp-test/)) |

## What we gain

- **Retrieval quality from maintained components:** language analyzers,
  decompounding, structure-aware chunking and a trained cross-encoder replace
  hand-rolled stemming, fixed-size chunks and prompt-based LLM reranking.
- **Less code to own:** roughly 40 % of Lancy 0.x's backend is infrastructure
  that now comes from components.
- **Troubleshooting:** in development, Langfuse traces show every step without
  code. In production, the answer records required for the audit trail carry
  the troubleshooting data, so no trace stack has to run there.
- **One serving stack:** every model behind vLLM, so memory budgets, versions and
  monitoring live in one place.
- **Scale and maintenance:** OpenSearch handles large KBs, pagination, facets and
  index swaps that Lancy 0.x implemented itself or did not have.

## Deployment

Containers on the production host (Threadripper), with Gemma already served
from the Spark:

| Container | Role |
|---|---|
| frontend | Next.js UI |
| backend | API, Haystack query pipelines, agent loop; Turso embedded |
| ingest worker | same image as the backend: Docling conversion (GPU), chunking, enrichment, indexing. It never opens the app database (Turso locks the file per process): it claims jobs and reports their end through the backend's internal endpoints, and reads pushed files from the intake volume it shares with the backend. A job cancelled, stopped or over its time limit ends by the worker replacing its own process, the only way to end a hung parser thread |
| opensearch | search engine, single node |
| vllm-embed | Qwen3-Embedding |
| vllm-rerank | Qwen3-Reranker |
| vllm-ocr | PaddleOCR-VL, the table reader; while ingesting |
| proxy | Caddy: TLS termination, the only published port; sets `X-Forwarded-For` to the client's address, replacing any the client sent, and the backend trusts it from the frontend only (`FORWARDED_ALLOW_IPS`) |

Seven containers, eight with the proxy. Turso adds none, since it is embedded in
the backend. The NLI model for the citation verifier (P1) adds one more
container (each vLLM instance serves one model), unless a small NLI model runs
in-process in the backend; the eval decides which model it is.

Development on the Spark adds Langfuse with its own six containers (web, worker,
Postgres, ClickHouse, Redis, MinIO), next to Gemma.

The price is operating more services than Lancy 0.x: OpenSearch and three vLLM
instances in production, Langfuse in development. The Docker Compose setup and
the target environment (a dedicated GPU host) carry that.

### Production layout

Two Compose projects, one per host, each with an `.env.example`; the guide is
[docs/deployment/](deployment/README.md):

- **LLM host** (`deploy/llm/`, the DGX Spark): the LLM on vLLM, and with the
  profile `retrieval` the reranker and the table reader. The LLM follows a moving image tag; `update-llm.sh`
  pulls its newest build and the model's newest snapshot, runs the three
  checks Lancy relies on (structured output, forced tool call, thinking
  outside the answer text) and restores the previous image and snapshot when
  one fails. The reranker and the table reader stay on the build their scores
  were measured with.
- **App host** (`deploy/app/`, x86-64 or ARM64 with one GPU): Caddy,
  frontend, API, worker, OpenSearch, embedder, and with the profile
  `local-models` the reranker and the table reader. Only Caddy publishes ports; it
  sends `/api/*` to the API directly (large pushes and streamed answers do
  not pass through Node) and the rest to the frontend, under one origin.
- **GPU placement, two layouts** chosen by `COMPOSE_PROFILES` and the
  models' URLs: the retrieval models in bf16 need ~31–32 GiB (embedder and
  reranker ~10.5 GiB each, table reader ~7 GiB, Docling ~3 GB). A single
  app host with 40–48 GB runs them all. On a 20 GB GPU (an RTX 4000 Ada
  with about 15 GB free) the embedder and Docling stay on the app host and
  the reranker and the table reader run on the LLM host, which has the room
  next to the LLM (0.62, 0.09, 0.06 of 121.7 GiB); a rerank then costs one
  LAN round trip. Every model keeps the precision the golden sets measured.
  FP8 embedder and reranker on the 20 GB card would keep the LLM host to the
  LLM, but are not measured yet.
- **Shared files:** API and worker mount the same `data/` (app database,
  intake folder, parse cache); only the API opens the database (Turso locks
  the file per process). Backups are a copy of `data/` with the API stopped,
  and of the OpenSearch volume.
- **Model endpoints:** the LLM checks an API key when one is set
  (`LLM_API_KEY` on both hosts; vLLM reads it from `VLLM_API_KEY`). The
  embedder, reranker and table reader check none: on the app host they sit
  on the internal network, on the LLM host the firewall guards their ports.
- **Images:** the backend (`backend/Dockerfile`) and frontend
  (`frontend/Dockerfile`: Next.js's standalone output on `node:22-slim`, as
  the unprivileged user `node`, telemetry off) are published to GHCR by
  each release (`.github/workflows/release.yml`) for `linux/amd64` and
  `linux/arm64`, signed with cosign, with SBOM and provenance. The frontend
  builds both platforms in one job under QEMU; the backend builds each on a
  native runner (emulating its CUDA PyTorch takes hours), pushed by digest
  and merged into one multi-platform image, with its build cache in the
  registry (GitHub's cache holds 10 GB, less than the dependency layer).
  The backend's 13 GB of dependencies are split: PyTorch, triton and the
  NVIDIA/CUDA packages come first, installed from the lock with their hashes,
  in a layer that changes only with them; then Docling's models; then the
  other dependencies and the code. A dependency bump or a release re-pulls
  only the small layers. The API and the worker run as the host's owner of
  `data/` (`LANCY_UID`, the image's own user `lancy` is UID 1000); the
  Hugging Face cache is mounted read-only.

