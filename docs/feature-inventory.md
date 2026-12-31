# Feature Inventory

Every capability of the new Lancy: what carries over from Lancy 0.x, what is
reworked, what is new, and what is left out. Each row has a phase.

- **P0** — the core; before the first users
- **P1** — the quality layer that follows directly
- **P2** — when the eval or a user need shows it is worth it

Status: **Carry** (same idea, re-implemented on the new stack), **Rework** (the
need stays, the solution changes), **New**, **Drop**.

## Target environment

The new Lancy targets one class of environment and does not scale down further.
It scales up through configuration only: model names and endpoint URLs are
settings, so a deployment with more GPU memory serves larger models, or places
models on other hosts, without separate code paths.

| | Dev | Production |
|---|---|---|
| LLM host | DGX Spark (GB10, ARM64, 128 GB unified memory); Gemma on vLLM uses 77 GB | DGX Spark: the LLM on vLLM, plus the reranker and the table reader (see the production budget) |
| Retrieval host | the same Spark, in the remaining ~50 GB; Lancy 0.x and the new backend run one at a time | Threadripper, x86-64, 64 GB RAM, 20 GB GPU (RTX 4000 Ada): backend, OpenSearch, embedder, Docling |
| Retrieval models | the production models, plus the 8B variants as a quality ceiling for the eval | Qwen3-Embedding-4B and Qwen3-Reranker-4B by default |
| Corpus | eval corpora | tens of thousands of documents, about 0.5–2.5 million chunks |

The backend runs on ARM64 in dev and x86-64 in production, so every container
image builds for both `linux/arm64` and `linux/amd64`.

### Production budget (Threadripper)

All retrieval models stay on the Threadripper, so the Spark remains a pure LLM
host. Work that needs the LLM (contextual blurbs, captions, query planning,
answers) goes to Gemma on the Spark over the network.

| GPU (20 GB) | Role | Approx. memory |
|---|---|---|
| Qwen3-Embedding-4B | dense embeddings, resident | ~9 GB |
| Qwen3-Reranker-4B | cross-encoder reranking, resident | ~9 GB |
| Docling models (layout, tables, OCR) | ingest only | ~3 GB |
| PaddleOCR-VL (table reader, `TABLE_VLM`) | ingest only | ~4–5 GB (6.3 GB measured on the Spark's unified memory, 1 GiB KV cache) |
| NLI model (citation verifier, P1) | resident | < 1 GB |
| Total | | ~21–22 GB; ~26 GB with the table reader |

| RAM (64 GB) | Approx. memory |
|---|---|
| OpenSearch heap | 12–16 GB |
| k-NN vectors: 2.5 million chunks × 2560 dimensions, fp16 | ~13 GB (fp32: ~26 GB) |
| Lucene file cache (BM25) | a few GB |
| Backend, ingest worker, frontend | ~6 GB |
| vLLM host processes | ~4–6 GB |
| Operating system | ~4 GB |
| Total | ~45–50 GB |

The GPU does not fit this plan: the table above, in bf16, needs ~21–22 GB of
the 20 GB, ~26 GB with the table reader, and ingest and queries run at the
same time, so no model can be unloaded while another works. The GPU is an Ada
generation card, so FP8 weights are possible (the 4B embedder and reranker
about 4 GB less each), but not measured yet. The deployment therefore keeps
the embedder (bf16) and Docling on the Threadripper (~13.7 GB) and runs the
reranker (bf16) and the table reader on the Spark next to the LLM, which has
the room in production (`deploy/`, [deployment/](deployment/README.md)). The
RAM fits with vectors stored as fp16, which is measured on the golden sets
before it is adopted. The 8B embedder runs only in the eval, to show how much
quality the 4B gives up; deployments with more GPU memory can serve it. The
embedder choice locks the index (a change means a full re-embed); the reranker
can be swapped freely.

Every model loads once per process, and a failed load is retried rather than
failing the documents queued behind it. On the shared Spark, Lancy 0.x lost
uploads to CUDA out-of-memory errors while loading Docling's layout model on a
cold start.

## Stack decisions

| Area | Choice | Why |
|---|---|---|
| Orchestration | Haystack 3 (Apache-2.0) | Library, not a platform: chunking and retrieval stay ours. Components for OpenSearch, Docling and OpenAI-compatible generators exist; its `Agent` covers the tool loop. deepset's commercial offering is a support and platform layer; the framework itself has no gated code. |
| Search engine | OpenSearch | Real inverted-index BM25 with per-language analyzers (German decompounding, ß/ss folding), k-NN, native hybrid fusion, filters, highlighting, aggregations and index aliases. |
| App database | Turso | Users, conversations, KB registry, DMS intake records, audit records, the event log, batch jobs. Embedded, no separate server process; WAL mode (concurrent reads, one writer); concurrent writes stay off until the embedded engine declares them stable. Chunks live in OpenSearch, not here. |
| LLM endpoint | vLLM via a thin OpenAI-compatible client | Guided JSON for citations, prefix caching for contextual blurbs. Other endpoints later through the same client interface and a per-model capability profile. No LiteLLM (two supply-chain compromises in 2026). |
| Embeddings, reranker | served by vLLM (pooling and score APIs) | One serving stack for everything. |
| Traces | Langfuse (self-hosted, MIT core), development and eval only | Raw LLM input and output, retrieval steps, datasets, experiment runs and judges while building. Production troubleshooting runs on Lancy's answer records instead, so production runs no trace stack; see [build-vs-use.md](build-vs-use.md). |
| UI | Next.js frontend from Lancy 0.5 (`/next` chat UI) as the starting point | Already rebuilt; free to change wherever it serves the citation experience. |

Open: the parser choice (see Ingestion). What each component provides and what
Lancy builds itself is mapped in [build-vs-use.md](build-vs-use.md).

## Ingestion

| Feature | Lancy 0.x | New Lancy | Status | Phase |
|---|---|---|---|---|
| Formats | PDF, MD, TXT, XLSX, XLS, EPUB, DOCX, DOC, EML with recursive attachments, images | PDF, DOCX, XLSX, PPTX, ODT, ODS, ODP, EML with recursive attachments, MD, TXT, in a push and in a corpus (`lancy.parsing.SUFFIXES`; a push of any other type is refused). EPUB to check (see BACKLOG.md). RTF and the legacy `.doc`/`.xls`/`.ppt` stay out: Docling converts them through LibreOffice, which the image does not carry; `.msg` is skipped at ingest and listed as skipped. HTML, SVG and XML stay out: originals are served on the app's own origin | Rework | P0 |
| EML | message plus each attachment through its own chunker (Lancy 0.x since 0.4.0; also in lcf) | Carry: header and body as chunks, attachments as child documents with a parent pointer to the message | Carry | P0 |
| Parsing | Docling, one path for everything | Native structure from born-digital files; layout model for PDFs; OCR only for pages without a text layer. Parser picked on table quality (see below) | Rework | P0 |
| Structure-aware chunking | fixed-token chunks with a header splitter | Chunks follow parser structure: section, table, list item, figure caption, email header/body. Each chunk keeps a parent pointer (section → document), heading path, page and bounding boxes | New | P0 |
| Tables | flattened into padded markdown; titles misattributed, merged cells duplicated, cell text truncated (backlog, ISO 27001 example) | Own chunk type with compact serialization; header row repeated when a table is split; full-width rows promoted to headings; dropped cells reported, never lost silently | Rework | P0 |
| Contextual chunk blurbs | — | 50–100 token "where this chunk sits" text generated by the LLM at ingest, prepended for embedding and BM25. Prefix caching keeps the cost down | New | P1 |
| Image captioning | optional, main LLM, caption inline in the text chunk | Captions for figures and photos (defect photos in 8D reports, drawings) via the main LLM if multimodal, else the document VLM | Carry | P1 |
| Image retrieval | separate Qwen3-VL image collection | Visual late-interaction retrieval (ColQwen class) only if the eval shows a gap on slides or scans | Drop → P2 | P2 |
| Language detection | per document, counted per KB | Per part (a document, or an email's attachment) over its whole text, since single chunks are often too short; a filter field (`detected_language`) beside the `language` a DMS pushes. Search needs none: every chunk is indexed under each language analyzer. In place (`lancy.parsing.part_language`, py3langid); existing KBs filled by `lancy.metadata`; the filter names the languages of at least 1 % of a KB's documents and offers the rest together as "Others", mostly tables and codes whose language the detection got wrong | Carry | P0 |
| Deduplication | SHA-256 per file, before parsing | Content hash per document and per chunk; only changed chunks re-embedded. In place: the same file for the same version is not indexed again (`unchanged`; other metadata updated in place); a document indexed again has its chunks replaced (new ones written, then the old ones not among them removed), so it never holds two sets and never leaves search meanwhile; each version records the ingest profile it was indexed under, and a re-index (`POST /api/v1/kbs/{kb}/reindex`, Admin › Documents) brings stale and failed versions to the current one from their stored files, after pushes. The same file under several document IDs: indexed under each, its passages shown once in search (the others named as "also in"), reported on the push, the version and in the event log. Not yet: re-embedding only the changed chunks | Rework | P0 |
| Versioning and deletion | planned (backlog: replace by `document_id`, delete endpoint, stale-version guard) | Documents have a DMS identity (number, revision, status, effective date). A new revision supersedes the old one; superseded documents stay searchable only on request. Explicit deletes and tombstones. In place: identity DMS ID + revision + version; the highest revision and version that is not invalid is current; earlier versions searchable on request; set invalid, delete (tombstones), or delete earlier versions on push | New | P0 |
| Index versioning | — | Index versioned by embedding model; blue/green swap when the model changes | New | P1 |
| Ingest sanitization | — | Unicode normalization, removal of hidden text (zero-width, white-on-white), HTML/markdown sanitization, provenance logged per chunk. In place: NFC and control-character removal; private-use glyphs and U+FFFD counted per document in the ingest report | New | P0 |
| Ingest quality checks | — | Per document after chunking: text and table cells in no chunk, garbled text (single-character lines, wrong glyphs inside numbers, undecodable characters), empty, oversized and dense chunks; kept with the document and shown as warnings, so a loss is visible instead of silently indexed. In place (`lancy.quality`): on the pushed version and in the admin document list, in the corpus ingest report, and over a corpus from the parse cache | New | P0 |
| DMS intake | upload API with metadata schema | Push only: Lancy provides API endpoints, and the DMS, a middleware or a script pushes documents with their metadata (category, type, revision, version). Lancy builds no DMS connector or middleware. In place: `PUT /api/v1/kbs/{kb}/documents/{doc_id}/revisions/{revision}/versions/{version}`, file plus metadata (fixed set, the rest kept in `extra`), links to related documents; the same file with other metadata replaces the metadata only, on the chunks without indexing again. The pushed title names the document in keyword search, embeddings, the reranker and every prompt (the file name when there is none); `external_url` becomes an "Open in DMS" link beside each source. Reference for a connector: [intake-api.md](intake-api.md) | Rework | P0 |
| Intake queries | — | Endpoints to list a KB's ingested documents with content hash, ingestion date and status, and the DMS metadata supplied with them, so the pushing side can reconcile what Lancy holds. In place: `GET /api/v1/kbs/{kb}/documents`, filtered by status, current, a change since a time (`updated_at`), sorted by document or by change, cursor-paged; a queued job's place in the queue; the indexed documents paged without a cap | New | P0 |
| Parser upgrade check | manual, backlog practice note | Script that chunks a fixed sample before and after a parser upgrade and diffs counts, sizes and chunk hashes. In place (`lancy.parser_check`): `snapshot` of a corpus or a listed sample (hashes, token sizes, quality warnings, failures; no document text), `diff` per document | Carry | P0 |
| Model server upgrade check | — | Before a new vLLM image or model revision is trusted with the index: compares the embedder's vectors and the reranker's scores on a fixed sample. In place (`lancy.model_check`): `snapshot` of the golden questions' keyword candidates in a KB (query and chunk vectors, rerank scores; no text), `diff` with cosine per vector, rank agreement and score drift; at cosine 0.999 or above the index stays, below it is re-indexed | New | P0 |
| Indexing control | progress, cancel, guard against concurrent runs | Background job queue with progress and cancel. In place: the intake queue in Turso, one worker, job state and step, cancel; the admin's Queue page (`GET /api/v1/admin/jobs`): the queue as a flow (queued, running, last day), the worker's last contact, running jobs with their step and pages read, a time limit per job (`INGEST_JOB_TIMEOUT_S`), stop and start of the whole ingest, the queued ones in the worker's order, the last day's outcomes with median run and wait times and the time left, finished jobs with their errors, cancel | Carry | P0 |

**Parser choice.** Most PDFs carry a text layer, so OCR is a fallback. Tables
are the real criterion: specs, FMEAs and standards are mostly tables, and
Docling's table serialization failed on exactly those documents in Lancy 0.x.
Document VLMs (PaddleOCR-VL, MinerU) are layout and table parsers as much as OCR
engines. The parser comparison runs on table-heavy text-layer PDFs, scored by the
golden set's `table` questions. Docling stays the candidate for DOCX, XLSX and
PPTX, where the structure is native. Measured so far: Docling's standard
pipeline loses long cells in dense tables (ISO 27001 Annex A), in the step that
places text-layer words into the predicted cells; PaddleOCR-VL reading each
table region recovers them. It is served by vLLM, so PaddlePaddle is not
needed; Docling's layout model finds the regions and keeps their boxes. It runs
as Docling's table-structure model (`TABLE_VLM`), and PDFs are read with
the pypdfium2 backend; both are the defaults. Together, on the private set,
reranked: R@10 0.88 → 0.97, nDCG@10 0.84 → 0.91; the synthetic sets about
equal. Where the table reader runs in production is part of the GPU budget
rework. Results and
timings are in [eval-plan.md](eval-plan.md) and [BACKLOG.md](../BACKLOG.md)
(parser comparison).

## Retrieval

| Feature | Lancy 0.x | New Lancy | Status | Phase |
|---|---|---|---|---|
| Hybrid search | BM25 (in-process) + semantic + RRF | OpenSearch BM25 + k-NN with native fusion; per-language analyzers. German analysis folds ß and ss together, so Swiss and German spellings find each other | Rework | P0 |
| Reranking | LLM reranking with a candidate pool | Cross-encoder (Qwen3-Reranker) over 50 hybrid candidates, each scored whole with its document title and a domain instruction | Rework | P0 |
| Query techniques | query expansion, HyDE, keyword extraction, set by the admin | Replaced by the agent loop, which writes its own queries. HyDE and multi-query stay eval candidates, not settings | Rework | P1 |
| Agentic retrieval | — (backlog: "RAG as a tool") | Tools: `search(query, filters)`, `exact_search(phrase or regex)`, `read_document(doc, range)`, `expand(chunk)` to the parent section. A planner splits the question, iterates, checks sufficiency, stops within a step budget. Easy questions take a one-shot path. In place (`lancy.agent`, on request): `search` and a closing check of the question's parts (`done`), its turns, tokens and searches shown live, ended by the user ("Answer now") or a time budget (`AGENT_TIMEOUT_S`) with the answer written from the passages found, every turn a tool call, a search budget; steps, exit reason and tool calls in the response and the answer record | New | P1 |
| Metadata filters | planned chat pre-filter | Filters in the `search` tool and in the UI: document type, product, status, date, language. In place (`lancy.filters`): per KB an admin chooses the fields offered (fixed fields, detected language, any `extra` key) and those a push must carry, and may preselect the last so many years of a date for new chats and searches; values per field with document counts, dates by range or by years; inside both sub-queries of the hybrid search. The chat (fixed per conversation, the agent bound to it, on the answer record), the Explorer, batch selection, the intake and the admin document lists. The agent choosing filters itself is open | Rework | P0 |
| Neighbour expansion | backlog | Parent pointers and the `expand` tool | Rework | P0 |
| Follow-up questions | always search again (backlog: decide) | The agent decides; the conversation's evidence pool stays available. In place: a follow-up starts from the previous turn's passages (cited first, up to `ANSWER_PASSAGES`, looked up again under the KB and version filter, so deleted or withdrawn ones drop out) with the last three turns' questions and claims as context, never as a source; the agent loop calls `done` at once or searches, writing out what the question refers to. A short question detected as a language the prompts do not name keeps the previous turn's language | Rework | P1 |
| Access control | — (everyone with the password sees everything) | Per knowledge base: each KB grants access to IdP groups. Every search is filtered inside the query to the KBs the user may access; restricted golden queries must return nothing. In place: KB registry and groups per KB in Turso (`lancy.kbs`), admin endpoints, the KB filter inside both sub-queries of every search, a KB the user may not read answered like an unknown one (404), admin rights not granting reading, `eval/check_access.py`. One KB per question; the filter takes several | New | P0 |
| Read documents in passes | picked documents larger than the context are read in passes | `read_document` tool plus map-reduce for whole-document questions | Carry | P1 |
| Document actuality | backlog | Effective date and status as filters; superseded revisions flagged in answers. In place: superseded and invalid versions searched only on request, then marked in the prompt and on each citation | Rework | P0 |
| Learned sparse (bge-m3) | backlog | Eval candidate alongside BM25 | — | P2 |
| GraphRAG | backlog | Only if the eval shows a multi-hop gap the agent loop does not close | — | P2 |

## Answers and citations

| Feature | Lancy 0.x | New Lancy | Status | Phase |
|---|---|---|---|---|
| Chunk citations | sources by UUID in a JSON field; the model mixes up filenames and UUIDs, so the sources panel is sometimes empty | Each chunk gets a short handle (`S1`, `S2`, …) when it enters the evidence pool, stable for the whole answer including agent iterations. The model never sees internal IDs; the server maps handles back. Guided JSON limits the citation field to handles actually issued, so an invalid citation cannot be produced. In place: `POST /api/v1/answer` | Rework | P0 |
| Quote matching | — | Each claim carries a verbatim supporting quote, string-matched against the cited chunk. Drives the highlight in the citation viewer. In place: one contiguous span per citation, matched on letters and digits; a citation whose quote is not found is red in the answer, with the quote on hover | New | P0 |
| Evidence levels | VERIFIED / CLAIMED / MISSING / MIXED per claim | Claim status from the verifier: supported, unsupported, or insufficient evidence | Rework | P1 |
| Abstention | prompt-level | "Insufficient evidence" as a first-class output, triggered by the sufficiency check or a low reranker score. In place: status answered / partial / insufficient evidence from the model, with what the sources do say still cited; a reranker-score threshold only once calibrated on the golden sets | New | P0 |
| Citation verifier | — | Entailment check per claim against the concatenated cited chunks (NLI model, LLM judge for multi-hop claims); unsupported claims are regenerated or flagged | New | P1 |
| Prompt-injection defense | — | Retrieved text delimited and treated as data; document content never triggers tools or side effects. In place for answers: sources in delimited blocks a passage cannot close, the model told to ignore instructions in them, no tools in the call | New | P0 |

## UI

| Feature | Lancy 0.x | New Lancy | Status | Phase |
|---|---|---|---|---|
| Chat | `/next` chat UI with document panel, conversations, streaming | Starting point, reshaped where needed. In place: the answer's options behind one button in the composer (switches for searching further, on by default, and for superseded versions; the thinking level, off, low or high, where the model offers levels, `LLM_THINKING_LEVELS`; an open conversation shows the options it ran with, from its answer records, and a new inquiry starts with those of the last question asked in the browser, kept in its local storage); conversations, the answer streamed (searches as they run, then each claim as written) with its progress shown until it is complete (the searches as a fold-out trace, a status line with the elapsed time), claims set as paragraphs, bulleted lists and numbered steps with emphasis (a `layout` per claim in the answer schema), a Stop button while an answer is written (the turn kept as stopped, with the claims so far), citation chips tied to the end of their sentence, passages rendered as Markdown with tables | Carry | P0 |
| Citation viewer | a citation opens its document in the panel | Full-screen view: cited chunks listed beside the rendered document; clicking a citation jumps to its position and highlights the quoted span. PDF first (page + bounding box); then renderers for DOCX, XLSX (sheet and cell range) and EML. P0 in place (`/view/{answer}?doc=&cite=`, opened from the documents panel: a document, or one passage): the answer's citations into the document in claim order (claim and quote), then the passages only read; the PDF as pages with each passage's items outlined (`boxes` per chunk, from Docling's provenance) and the quotes marked, found on the page's text the way the backend matches quotes; ↑/↓ between passages, Esc back to the chat; download of the original. P1 in place: DOCX, XLSX and email with its attachments shown as Docling parsed them (`lancy.structure`: headings, sheets, lists, tables with spans, in reading order), each passage's items framed (`refs` per chunk) and its quotes marked; a PDF switches between its pages and the parsed view, which shows where parsing went wrong. A document missing from the parse cache shows its passages as indexed | New | P0 (PDF), P1 (other formats): done |
| Document panel | cited, sent, discarded passages; semantic vs keyword | Carry, plus the agent's steps (queries issued, documents read) | Carry | P1 |
| Open follow-ups | — | New ([ADR 0002](adr/0002-open-follow-ups.md)). From the second question of a chat, "Open" answers the next one freely in Markdown from the previous answer and its sources (a table, simpler words, a summary), without a new search: citations by handle as chips, no quote check, marked as an open answer; copied or downloaded as a Markdown file. Off again after each question | New | P1 |
| Ask about documents | — | New ([ADR 0001](adr/0001-ask-about-documents.md)). A chat scoped to up to 10 chosen documents of its KB, chosen in the document search (checkboxes and "Ask about these documents", or "Ask about this document" in the side panel) or from an answer's documents panel. Every turn answers from them alone: read whole when the answer's prompt stays within `DOCUMENT_READ_TOKENS`, else the scope is searched, and the answer says which (status line, a note when searched). Chosen versions are read whatever their status. The composer shows the scope as a locked chip and estimates before the first question whether it will be read in full | New | P1 |
| Document search | — | New. A new inquiry is a question (the chat) or a document search (`/search`, chosen on the empty page; the search bar drops in, the composer leaves). The search ranks a pool of 50 passages with the reranker and lists the documents they come from, best first, up to 30: title, file name, document type, DMS ID and revision, release date, the best passage's heading and words with the keyword hits marked, how many passages, which searches found it; documents whose name holds every search word or whose DMS ID is the search above them; first, the master data objects (up to 6, a symbol per type) the query names by key, alias, label or ERP reference, then those the five best documents are about, each opening its timeline. A click on a document shows the document's passages in the side panel, and the viewer opens the document at them. The KB, the filters and the superseded option as in the chat. Each search is saved with its result when it runs and listed in the history beside the chats (`/search/{id}`): opened again, it shows the result as found, without searching, and the documents checked in it; "Search again" refreshes it, and the same search run again updates the saved one rather than adding another. A link with the search in its address (`/search?kb=…&q=…`) runs and saves it | New | P1 |
| Retrieval Probe | ranked chunks with per-method scores, top-k cut-off | Carry. The same endpoint feeds the eval harness. In place: the Explorer's probe (`/explore`): query, top-k, reranking and superseded switches, timings per step. It shows the reranker's whole pool, ranked, with a line after top k (what an answer gets) and the rest dimmed below; per passage its rank and how far reranking moved it, which searches found it (keyword, vector) with their raw scores, the fused score and the reranker's, and its keyword hits marked in the text. Above the passages: how many each search found, and the keyword hits across the pool | Carry | P0 |
| Chunk Browser | browse chunks by metadata filter | Carry, plus the parent tree and table chunks rendered as tables. In place: the Explorer's chunk browser. A document is found by part of its file name (`GET /api/v1/kbs/{kb}/chunk-documents`: matching documents with chunk count and token sizes, smallest, median and largest); its chunks then show as a bar per chunk's token size and as a list in document order (`GET /api/v1/kbs/{kb}/chunks?doc=`), optionally only those holding some words, with headings, pages and token counts, tables rendered, and a link to the original. Parent tree open | Carry | P1 |
| KB Analytics | chunk size and per-document histograms, ingestion history | Carry. In place: the Explorer's Statistics tab (`GET /api/v1/kbs/{kb}/stats`): sizes, short and over-long chunks, both histograms (also as tables), the longest chunks; ingestion history is in the event log | Carry | P2 |
| Batch Analysis | typed question rows, generated JSON Schema, server-side jobs, CSV/JSON export | Carry, with a verbatim quote per answer checked against the document, "not stated" a legal answer for every type, and documents longer than the context read in parts and combined rather than skipped. In place (`lancy.analysis`: `POST /api/v1/kbs/{kb}/analyze` processes one full document; `lancy.batch`: jobs on the server, the Batch page, question sets, CSV/JSON export; `batch` token scope); documents found by name under the KB's filters, or named in a pasted list (DMS numbers, paths, file names). Direct mode: one instruction instead of questions (a mass rewrite or summary), each document's reply kept as Markdown, copied per document or downloaded as a zip; saved as a set like questions. A finished job's questions or instruction can be saved as a set from its result view | Carry | P1 |
| Document piles | private uploads per session | Carry | Carry | P2 |
| Admin RAG settings, presets | many knobs, presets | Few settings, each backed by an eval result. Presets dropped. In place: the reranker instruction per KB in the admin UI, with the deployment's shown as the default; on the General page the reranker's candidates, the passages an answer is written from and the agent's searches, each with its measured effect, over the deployment's defaults; on the LLM page the endpoint, model and thinking settings over the deployment's, saved only after a check (endpoint, model and context length, a tool call, JSON-schema output) and in force from the next question without a restart; the key stays in the environment | Rework | P1 |
| Administration | admin page: KBs, ingestion log, failed files, database stats, usage analytics, settings | KBs (title, groups, reranker instruction; deleted with their chunks, documents and batch jobs, answer records kept), documents per KB (state, errors, upload through the intake, invalid, delete one or all a filter leaves, re-index with a preview of what it works from), accounts (a local account's password reset by an admin), API tokens with KB and endpoint scopes, statistics (answers per day, KB and status, follow-ups, agent share, speed, tokens, logins, ingestion, database and index per KB, the server's version and uptime; the release also in the user menu), the event log (logins, ingestion, retention runs, KB deletions and password resets), data retention, the login settings with checks. In place (`/admin`) | Rework | P0 |
| Data retention | conversations older than N months deleted, by hand or automatically at startup; SQLite auto-vacuum; daily file backup | One rule each for chats with their answer records (a chat by its last turn, so an ongoing one stays whole; API answers by their own age; saved searches by their last search), raw LLM exchanges (the record stays), the event log and batch analyses with their results (a running one stays); each off or a period; a preview of what is due, applied daily or at once, each run logged. Off by default, since answer records are the audit trail. Backups are the deployment's (a copy of the Turso file). In place (`lancy.retention`, `/admin/retention`) | Carry | P0 |
| Generation stats | duration, tokens/s, model | Carry, from the answer record. In place: under each answer, the passages it got of how many the reranker ranked (each search's pool, `candidates` on its step), the seconds split into search, reranking, loading a document scope, the agent's own turns, and the model reading the prompt, thinking and writing (so growing KBs and long scopes show where the time goes; while the answer is written, the chat shows the phase, thinking with its tokens so far), and tokens per second (the answer's own output over its generation time); medians in the statistics | Carry | P0 |
| Feedback | backlog (thumbs) | Thumbs, citation clicks and "no answer" events in the answer record; failed answers exported to the development environment for annotation and promotion into the golden set | New | P1 |
| i18n | DE / EN / FR / IT | Carry. The German UI uses Swiss spelling (ss). Dates and times in the Swiss format (31.12.2026, 14:05) in every UI language, also where they are typed; one setting in the frontend (`lib/dates.ts`) | Carry | P0 |
| Colour theme | light and dark | Light and dark, following the system or chosen in the user menu (kept in the browser, applied before the first paint). A hidden cyber theme in lancy.tech's colours (a long press on Dark): violet on obsidian, contrast kept at 4.5:1 or more, Orbitron titles, body text in JetBrains Mono or the usual sans (switch in the menu), a neon glow and lancy.tech's drifting grid (still under reduced motion). A hidden paper theme (a long press on Light) for a light screen that is not bright: warm light grey pages with white sheets, IBM Plex Sans for the interface and IBM Plex Mono for document text, quotes in yellow and citations as [1] instead of S1, contrast kept at 4.5:1 or more. The fonts are bundled at build time (`next/font`), so the browser never asks Google. In place | Carry | P0 |
| Branding | partial | Carry the existing scope | Carry | P2 |

## Platform, security, operations

| Feature | Lancy 0.x | New Lancy | Status | Phase |
|---|---|---|---|---|
| Auth | shared password, role-separated passwords, or SSO (OIDC / LDAP / AD) | Individual accounts only (regulated environment, audit trail): OIDC / LDAP / AD, plus local accounts in Turso for dev. In place (`lancy.auth`): LDAPS bind as the user against AD, direct groups from `memberOf` taken at every login, sessions (cookie or Bearer, SHA-256 of the token stored), local accounts with scrypt hashes, API tokens with KB and endpoint scopes for scripts and systems; OpenID Connect (Keycloak, Entra ID, …) as the other method, groups from a claim (`lancy.oidc`). Settings, a check without any user and a test login in the administration | Rework | P0 |
| Roles | admin / user | Carry; ACL groups from the IdP. In place: admin from one directory group (`ADMIN_GROUP`); admins manage KBs, groups, tokens and accounts | Carry | P0 |
| Conversation ownership | checked on every route | Carry. In place (`lancy.conversations`): every lookup names the user, so another user's conversation, also an admin's view of it, and one on a KB the user may no longer read answer 404; deleting hides a conversation and keeps its answer records | Carry | P0 |
| Answer records | — | Per answer: user, question, retrieved and cited chunk IDs with document revisions, model, prompt version (audit trail), plus timings, token counts, search hits and feedback. Answers stay reproducible and reviewable. In place with the user and, for pushed documents, each source's DMS ID, revision, version and superseded or invalid state; feedback follows with the UI. A failed answer is recorded too (status `failed`, the service that could not be reached and its setting, otherwise the exception's class; no claims), so every question asked leaves a record. A user reads their own records, an admin every record | New | P0 |
| Tracing | per-conversation config snapshot | Langfuse traces via Haystack's tracing integration in development and eval; in production, optionally to an existing OpenTelemetry backend | Rework | P0 |
| LLM debug | admin switch; raw LLM prompts and responses in a log file | Admin switch: while on, every LLM call's raw input and output is stored with the answer record and shown in the admin UI. In place (`lancy.debug`): the switch on the log page; the record keeps the agent loop's messages with tool calls and results, the answer prompt and the raw reply; admins open it under each answer | Carry | P0 |
| Troubleshooting tools | keyword-search debug recording, ingest event log, usage and per-model performance statistics | Search hits per step, timings and token counts in the answer records; an event log for logins and ingestion; usage and performance statistics computed from both, shown in the admin UI. In place (`lancy.events`, `GET /api/v1/admin/events`): every login attempt (success, failed, blocked, directory error; user name and address), and every pushed version's outcome (indexed with chunks, duration and file size; failed with the error; cancelled, invalid, valid, deleted); filtered by kind, outcome, KB and period | Carry | P0 |
| OpenAI-compatible API | `POST /v1/chat/completions` | Carry, for n8n and other clients | Carry | P2 |
| Backends | Ollama, OpenAI, Anthropic, LiteLLM; four embedding backends; ChromaDB or pgvector | One of each: vLLM, OpenSearch, Turso | Drop | — |
| Deployment | `start.sh` on bare metal | Docker Compose, multi-arch images, pinned by digest | Rework | P0 |
| Supply chain | Dependabot | Dependencies pinned by hash, SBOM and OSV scan in CI | New | P0 |
| Offline operation | backlog (offline mode, egress audit) | No outbound traffic at runtime; egress audited | Rework | P0 |
| Rate limiting | backlog | Per-user limits and request queueing. In place for logins: failed logins per user name and per address within a window, refused before the directory is asked (P0, since each attempt is an AD bind) | Rework | P1 |
| Eval harness | — | See [eval-plan.md](eval-plan.md); retrieval and generation metrics gated in CI | New | P0 |
| Judge calibration | — | LLM judge checked against human labels (κ ≥ 0.6) | New | P1 |
