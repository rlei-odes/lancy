# ADR 0005: Master-data entity graph and object timelines

Status: proposed (26.12.2026).

## Context

Lancy indexes manufacturing documents pushed from a DMS (8D reports,
specifications, SOPs, meeting minutes, emails, test reports) and answers
questions over a knowledge base, optionally narrowed by metadata filters
(`lancy.filters`) or a hand-picked document scope
([ADR 0001](0001-ask-about-documents.md)).

When a question is about a concrete business object — in practice a **Project
ID** (roughly equivalent to a sold part number, such as `M47119` or
`123456_A_003`), or a **Customer** — standard top-k retrieval runs into four
gaps:

1. **Scattered history:** hundreds of documents and years of context belong to
   one project; top-k search returns isolated passages without chronology or
   overview.
2. **Mixed-topic documents:** meeting minutes, email threads and registers
   mention several projects in one file. Linking only at the document level
   pulls unrelated sections into scope, whereas chunk-level links isolate the
   exact passages that refer to a project. Conversely, generic SOPs or
   supplier-part documents belong to no project at all.
3. **Synonyms and indirect references:** the same project is named by its
   Project ID (`M47119`), a sales part number, a customer's internal part
   number, or indirectly through an ERP transaction (for example, a delivery of
   200 pieces under sales order `SO-2025-88412` and batch `B-2025-041` that a
   later customer complaint references without ever writing `M47119`).
4. **Costly synthesis at query time:** building a timeline or overview of an
   object on the fly would take multiple LLM calls per question, whereas idle
   overnight capacity on the LLM host can precompute timelines and context
   briefs ahead of time so retrieval stays fast.

**Rule 1: existing functionality stays unchanged.** Every existing KB,
intake push, metadata filter, document scope, chat, search, agent loop, batch
analysis and test keeps working as-is when no entities are configured or
selected.

**Zero new dependencies.** The design uses only components already in Lancy
([build-vs-use.md](../build-vs-use.md)):

| Piece already in Lancy | Role in this design |
|---|---|
| Turso (`pyturso` 0.8.4) | Stores entity types, master data objects, aliases, relations, ERP events and references, document/chunk links, extracted events, per-KB briefs and the entity queue. Verified: `WITH RECURSIVE` CTEs and JSON functions work; `FTS5` and non-experimental generated columns are absent, so normalized keys are stored in Python and fuzzy lookup uses OpenSearch. |
| OpenSearch 3.x (`faiss` k-NN, native hybrid query) | Stores `entities_subject` and `entities_mention` keyword arrays on chunks (updated in place via `update_by_query`, no re-embedding, like `lancy.metadata`). Pre-filtering in both BM25 and k-NN sub-queries is already in `lancy.search.HybridRetriever`. A small `lancy-entities` index serves fast prefix/fuzzy/alias autocomplete (`@` mentions and `find_entity`). |
| vLLM (`Qwen4-35B-A3B` with guided JSON + prefix caching) | Extracts dated timeline events and refreshes per-`(kb, entity)` context briefs during the configured night window, reusing `lancy.answer` / `lancy.analysis` patterns. |
| API background loops (`api.py`) | `retention.loop`, `batch.loop` and `originals.loop` run in the API process (the only process allowed to open the Turso file). An `entities.loop` follows the exact same pattern. |
| `lancy.scope` and `lancy.tokens` | `scope.py` already reads small document sets in full with prefix caching; `tokens.py` already issues KB- and endpoint-scoped API tokens (`lk_…`). |

**External tools considered and left out:**

- **FalkorDB:** lightest dedicated Cypher graph DB; kept as a later swap behind
  the `lancy.entities` interface only if deep multi-hop BOM traversals outgrow
  Turso recursive CTEs.
- **Neo4j:** too heavy on RAM for the 64 GB Threadripper alongside OpenSearch
  and k-NN vectors.
- **KuzuDB (and forks):** upstream archived in late 2025; adopting a young C++
  fork adds unnecessary supply-chain risk.
- **`docling-graph`:** pulls in `litellm` as a core dependency, which violates
  Lancy's dependency policy.
- **Graphiti (Zep) / Microsoft GraphRAG / LightRAG:** oriented toward
  open-ended LLM entity discovery rather than authoritative pushed master data
  with DMS revisions and quote-verified citations. We borrow Graphiti's
  *episodic timeline* idea (each ingested document or ERP transaction adds
  dated facts to an entity's timeline) without adopting its stack.

## Decision

### 1. Push-only Master Data & ERP Events API (no connectors)

Lancy builds no ERP connector and stores no ERP credentials or SQL queries.
External sync scripts push master data objects, aliases, relations, ERP events
and optional explicit document links via REST endpoints using API tokens with
two new scopes in `lancy.tokens`: `entities:write` and `entities:read`.

Scale target: **thousands** of master data objects (starting with `project` and
`customer`), typically inside one large KB, while remaining safe across
multiple KBs with separate `kb_access` groups.

| Method and path | Scope | Purpose |
|---|---|---|
| `PUT /api/v1/entity-types/{type}` | `entities:write` | Register or update a type (`label`, `description`, `key_pattern`, `context_words`, `metadata_fields` such as `["extra.project_id"]`). |
| `GET /api/v1/entity-types` | `entities:read` / user | List entity types. |
| `PUT /api/v1/entities/{type}/{key}` | `entities:write` | Idempotent upsert of one master data object (`label`, `status`, `match_mode`, `aliases`, `attributes`, `relations`). |
| `POST /api/v1/entities/{type}/bulk` | `entities:write` | Bulk upsert (`mode: "upsert"`) or full snapshot (`mode: "snapshot"`, soft-deactivates missing keys with `max_drop_percent` safety guard, default 20 %). |
| `DELETE /api/v1/entities/{type}/{key}` | `entities:write` | Soft-deactivate (`active = 0`; keeps historical links intact). |
| `GET /api/v1/entities/{type}` | `entities:read` | List/reconcile pushed objects (`active`, `since`, cursor-paged via `X-Next-Cursor`). |
| `POST /api/v1/entity-events/bulk` | `entities:write` | Idempotent upsert of ERP events by `external_id` (sales orders, deliveries, batches, complaints), each linked to one or more entities and carrying optional `references` (order numbers, batch numbers). |
| `DELETE /api/v1/entity-events/{external_id}` | `entities:write` | Remove a pushed ERP event. |
| `PUT /api/v1/kbs/{kb}/entities/{type}/{key}/documents` | `entities:write` | Optional explicit `(entity -> doc_id)` links when the ERP/DMS already knows them. |
| `GET /api/v1/kbs/{kb}/entities/suggest?q=…` | user | Fast autocomplete for `@` mentions in the chat composer and document search (searches key, aliases, label; returns type, key, label, doc count). |
| `GET /api/v1/kbs/{kb}/entities/{type}/{key}/timeline` | user / `entities:read` | Precomputed brief, ERP events, chronological documents/events, aliases and related entities within the KB. |

**Aliases ("synonyms"):** every entity can carry any number of aliases, each
with an optional `kind` (e.g. `sales_part_no`, `customer_part_no`, `legacy_id`)
and `match_mode` (below).

**ERP events and reference bridging:** an ERP event pushed via
`POST /api/v1/entity-events/bulk` carries:

- `external_id`: idempotent key (e.g. `SO-2025-88412`)
- `event_date`: `YYYY-MM-DD`
- `category`: `sales_order`, `production_batch`, `delivery`, `rma`, `complaint`, `invoice`, `credit_note`; others are kept as pushed
- `summary`: human-readable line (e.g. `"200 pcs of M47119 sold to ACME GmbH (SO-2025-88412, Batch B-2025-041)"`)
- `quantity` with `unit`, `value` with `currency`: optional amounts as numbers, from which each year's deliveries less returns and invoices less credit notes are summed (never across units or currencies)
- `entities`: one or more linked objects (e.g. `[{"type": "project", "key": "M47119"}, {"type": "customer", "key": "C-0042"}]`)
- `references`: optional transaction identifiers (`[{"ref": "SO-2025-88412", "ref_type": "sales_order"}, {"ref": "B-2025-041", "ref_type": "batch"}]`)

When a later document (such as a customer complaint or 8D report) mentions
`SO-2025-88412` or `B-2025-041` without naming `M47119`, deterministic linking
matches the reference in `entity_event_ref` and links the document/chunk both
to the event and transitively to `project:M47119` and `customer:C-0042`.

### 2. Deterministic matching and confidence scoring

Documents may match one entity, several entities, or none at all (generic SOPs,
supplier components). Identifiers vary in specificity: structured numbers like
`M47119` or `123456_A_003` are distinctive, whereas plain numeric IDs like
`47119` collide with quantities, DIN standards, postal codes and phone numbers.

Matching therefore uses three rules:

1. **Identifier specificity (`match_mode`):**
   - `any`: matches in metadata, titles and body text on word/token boundaries
     (case-insensitive, separator-normalized where appropriate). Default for
     distinctive keys/aliases (letter prefix or structured separators like
     `M47119`, `123456_A_003`, or length >= 7 alphanumeric).
   - `metadata_or_context`: matches automatically in DMS metadata and explicit
     links, and in document text **only** when either (a) preceded within ~40
     characters by a configured `context_words` token of its `entity_type`
     (e.g. `Projekt`, `Project`, `Art.`, `Artikel`, `Part`, `Teil`, `Kunde`,
     `Auftrag`, `Order`, `Batch`, `Charge`, `Ref`) or (b) another `any`-mode
     key/alias of the same entity already matched in the same document. Default
     for bare short numbers (digits only, length < 7).
   - `metadata_only`: never matched in free text; used only for DMS metadata
     fields and explicit API links.

2. **Document role (`subject` vs. `mention`) and `confidence` (`0.0–1.0`):**
   - **Explicit DMS metadata (`entity_type.metadata_fields`) or API link:**
     `role = "subject"`, `confidence = 1.0`, `source = "metadata"` / `"api"`.
     Every chunk of the document inherits the tag in `entities_subject`.
   - **Filename or DMS title match:** `role = "subject"`, `confidence = 0.95`,
     `source = "title"`. Multiple distinct entities in a title (e.g. a
     comparison report) all become `subject`.
   - **Event-reference bridge match (`entity_event_ref`):** links the matched
     chunk(s) to the event's entities with `source = "event_ref"`,
     `confidence = 0.85`; promoted to document `subject` if the reference is in
     the title/header or accounts for >= 60 % of same-type matches.
   - **Body-only text matches:** for each candidate entity `E` of type `T`:
     - `match_count`: total matched occurrences of `E` (key + aliases) across
       the document's chunks.
     - `match_share`: `E`'s occurrences divided by all occurrences of entities
       of the *same type `T`* in the document (so a Customer match does not
       dilute a Project's share).
     - **Promoted to `subject`** when `E` appears in the first chunk/header OR
       (`match_count >= 2` and `match_share >= 0.60`), with
       `confidence = round(0.70 + 0.20 * match_share, 2)` (capped at `0.90`;
       reduced by `0.10` if matched solely via `metadata_or_context`).
     - **Otherwise `mention`:** document gets `role = "mention"` with
       `confidence = round(0.45 + 0.20 * min(match_count, 5) / 5, 2)` (reduced
       by `0.10` if context-only), and **only the specific chunks where `E`
       appeared** are written to `entity_chunk` and tagged in OpenSearch
       `entities_mention`.
   - **Zero-entity documents:** if nothing matches, zero rows are written.

Every link records `role`, `source`, `confidence`, `match_count` and
`match_share` so links are inspectable and tunable without guessing.

### 3. OpenSearch tagging without re-embedding

Two keyword array fields are added to the existing chunk index mapping in
`lancy/search.py` (`_ADDED_FIELDS`, applied in place via `put_mapping`):

- `entities_subject`: keyword array of `"<type>:<key>"` (e.g. `"project:M47119"`)
- `entities_mention`: keyword array of `"<type>:<key>"`

Updates to links apply directly to existing chunks via OpenSearch
`update_by_query` / bulk partial update — no re-parsing and no re-embedding.

A dedicated small index (`<OPENSEARCH_INDEX>-entities`, e.g.
`lancy-entities`) stores one document per active master data object (`type`,
`key`, `key_norm`, `aliases`, `label`, `status`, `attributes`) for fast
prefix/fuzzy autocomplete (`@` mention suggestions and `find_entity`).

### 4. Separate Entity & Timeline Queue and Admin Night Window

Linking newly ingested documents is fast (pure deterministic regex/token
lookup + OpenSearch update), whereas **retroactive linking** (scanning
existing chunks when new master data objects or ERP references are pushed) and
**LLM summarization** (extracting dated timeline events from documents and
refreshing per-`(kb, entity)` context briefs) are queued asynchronously in a
dedicated `entity_job` table, separate from `intake_job`.

Job kinds in `entity_job`:
- `link_doc`: deterministic linking of one newly indexed/re-indexed document
  version against all active entities and event references (fast; runs inline
  at ingest end or immediately via queue).
- `link_entity`: retroactive OpenSearch lookup + chunk tagging when a new
  entity, alias or ERP event reference is pushed after documents already exist.
- `summarize_doc`: overnight LLM call (guided JSON + vLLM prefix caching) to
  extract dated `entity_event` entries (`origin = 'document'`) for a document's
  linked entities.
- `summarize_entity`: overnight LLM call rolling up a `(kb, entity)`'s events
  (both `erp` and `document` events) into a compact, citation-backed
  `entity_brief`.

**Admin → Queue (separate section):**
Below the existing Document Intake Queue, an **Entity & Timeline Queue**
section shows:
- Counts by state (`queued`, `running`, `done`, `failed`) split by linking vs.
  summarization jobs.
- Current running job, recent outcomes with errors, pause/resume toggle, and a
  **"Run now"** button (runs queued jobs immediately outside the night window,
  useful in dev and after urgent pushes).

**Admin Night Window settings** (stored in `app_setting` under `night_window`,
configured in Administration → Queue or Administration → General):
- `enabled`: boolean (default `false` until configured, or `true` with
  configurable hours).
- `start` / `end`: wall-clock times in deployment timezone (e.g. `22:00` to
  `06:00`, `Europe/Zurich`; supports crossing midnight).
- `mode`:
  - `"all"` (**recommended**): carry out *all* queued entity work (both
    retroactive `link_entity` and LLM `summarize_*`) only during the night
    window; fast single-doc `link_doc` still runs at ingest time so freshly
    pushed documents are immediately findable by entity.
  - `"summarize_only"`: run retroactive `link_entity` immediately as master
    data arrives; defer only LLM `summarize_doc` / `summarize_entity` to the
    night window.

The runner (`lancy.entities_worker.loop`) runs inside the API process beside
`batch.loop` and `retention.loop`, committing Turso writes in small
transactions per job (never holding a Turso write lock across vLLM or
OpenSearch HTTP calls).

### 5. Mode 1 UX: `@` mentions and Entity Timeline (built first)

We build **Basis + Mode 1** first; Mode 2 (adding `find_entity` /
`entity_timeline` / `related_entities` tools to the open-chat agent in
`lancy/agent.py`) follows cleanly on the same backend once Mode 1 is verified
on real/synthetic data.

**`@` mention selection in the chat composer (`frontend/src/components/composer.tsx`):**
- Typing `@` in the composer opens an inline autocomplete popover backed by
  `GET /api/v1/kbs/{kb}/entities/suggest?q=…` (keyboard navigation ↑/↓/Enter/Esc).
- Selecting an entity inserts/attaches a locked scope chip (e.g.
  `Project: M47119 — Actuator Assembly`), and allows attaching **one or more**
  entities to a conversation (e.g. `@M47119` and `@M47120` to compare, or
  `@M47119` and `@ACME`).
- Stored on `conversation.entities` (JSON list of `{"type", "key"}`), beside
  `conversation.filters` and `conversation.documents`. Conversations without
  `entities` behave identically to today.
- A toggle on the scope chip controls `include_mentions` (off by default:
  focus on `entities_subject` + direct chunk matches; on: include every
  chunk-level mention across multi-project docs).

**Answering in an entity-scoped conversation:**
- The hybrid search adds a filter on `entities_subject` (or `entities_subject`
  OR `entities_mention` when `include_mentions` is on) inside both sub-queries
  of `lancy.search.HybridRetriever`, alongside the existing KB and superseded
  filters.
- When the entity's linked current documents fit within `DOCUMENT_READ_TOKENS`
  (and `documents` count is small), the existing `lancy.scope` full-read path
  can read them whole with prefix caching.
- Any pushed **ERP events** and the precomputed **`entity_brief`** (scoped to
  the conversation's KB!) are passed to the answer prompt inside a clearly
  delimited `<entity_context>` data block, while document chunks keep their
  `S1, S2, …` handles, verbatim quote checks and PDF citation viewer links.

**Entity Timeline view:**
- Clicking an entity chip (or opening `/entities/{type}/{key}?kb=…`) shows:
  1. Master data header (key, type, label, status, aliases, attributes, related
     entities).
  2. Precomputed context brief (when generated) with clickable citations.
  3. The last two years on one track: **ERP events** on the line, **documents**
     above it. Choosing one marks the events of the same order, found through
     the ERP references they share.
  4. The timeline in two lanes, ERP events beside documents, month by month.
     The last two years are open; every earlier year is one line with its
     quantities, and opens to the same view. Years without entries keep their line,
     so distances in time stay visible. Facts extracted from documents are
     folded per month, since a document yields many.
  5. **"Ask about `@M47119`"** action starting a scoped chat.

### 6. Access control

- Every document link, chunk link, extracted event and precomputed
  `entity_brief` is strictly scoped by `kb` and filtered against the user's
  readable KBs (`kb_access`).
- `entity_brief` is always computed **per `(kb, entity_id)`**, never merged
  across KBs with different permissions, preventing cross-KB information leaks.
- ERP events and master data records are visible to authenticated readers of a
  KB (with optional future `kb` restriction on sensitive types such as
  `customer` if multiple KBs with different groups are introduced).
- Sales figures (invoices, credit notes, event values) are left out of every
  response, answer and brief unless an admin turns them on: Lancy is no sales
  report, and its readers are not chosen for access to sales data. The filter is
  in the event queries (`lancy.entities._visible`), not in the UI.
- Extracted summaries and ERP event text are treated as untrusted data inside
  delimited prompt blocks.

## Turso schema (verified on `pyturso` 0.8.4)

Added to `lancy/db.py` (`_SCHEMA`), plus one new nullable column
`conversation.entities TEXT` in `_ADDED_COLUMNS`:

```sql
CREATE TABLE IF NOT EXISTS entity_type (
    type            TEXT PRIMARY KEY,
    label           TEXT NOT NULL,
    description     TEXT NOT NULL,
    key_pattern     TEXT,
    context_words   TEXT NOT NULL DEFAULT '[]', -- JSON list for metadata_or_context aliases
    metadata_fields TEXT NOT NULL DEFAULT '[]', -- JSON list, e.g. ["extra.project_id"]
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS entity (
    id         INTEGER PRIMARY KEY,
    type       TEXT NOT NULL REFERENCES entity_type(type),
    key        TEXT NOT NULL,
    key_norm   TEXT NOT NULL,                   -- normalized in Python (upper alnum)
    match_mode TEXT NOT NULL DEFAULT 'any' CHECK (match_mode IN ('any', 'metadata_or_context', 'metadata_only')),
    label      TEXT,
    status     TEXT,
    attributes TEXT NOT NULL DEFAULT '{}',      -- JSON
    active     INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL,
    UNIQUE (type, key)
);
CREATE INDEX IF NOT EXISTS entity_type_norm ON entity (type, key_norm);
CREATE INDEX IF NOT EXISTS entity_norm      ON entity (key_norm);

CREATE TABLE IF NOT EXISTS entity_alias (
    entity_id  INTEGER NOT NULL REFERENCES entity(id) ON DELETE CASCADE,
    alias      TEXT NOT NULL,
    alias_norm TEXT NOT NULL,
    kind       TEXT,                            -- sales_part_no, customer_part_no, legacy_id
    match_mode TEXT NOT NULL DEFAULT 'any' CHECK (match_mode IN ('any', 'metadata_or_context', 'metadata_only')),
    source     TEXT NOT NULL DEFAULT 'api',
    PRIMARY KEY (entity_id, alias)
);
CREATE INDEX IF NOT EXISTS entity_alias_norm ON entity_alias (alias_norm);

CREATE TABLE IF NOT EXISTS entity_edge (
    src_id     INTEGER NOT NULL REFERENCES entity(id) ON DELETE CASCADE,
    rel        TEXT NOT NULL,                   -- FOR_CUSTOMER, DERIVED_FROM, ...
    dst_id     INTEGER NOT NULL REFERENCES entity(id) ON DELETE CASCADE,
    attributes TEXT NOT NULL DEFAULT '{}',
    source     TEXT NOT NULL DEFAULT 'api',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (src_id, rel, dst_id)
);
CREATE INDEX IF NOT EXISTS entity_edge_dst ON entity_edge (dst_id, rel);

CREATE TABLE IF NOT EXISTS entity_document (
    kb          TEXT NOT NULL,
    doc         TEXT NOT NULL,
    doc_id      TEXT,
    entity_id   INTEGER NOT NULL REFERENCES entity(id) ON DELETE CASCADE,
    role        TEXT NOT NULL CHECK (role IN ('subject', 'mention')),
    source      TEXT NOT NULL,                  -- metadata, api, title, event_ref, text
    confidence  REAL NOT NULL DEFAULT 1.0,
    match_count INTEGER NOT NULL DEFAULT 0,
    match_share REAL,
    doc_date    TEXT,                           -- YYYY-MM-DD
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (kb, doc, entity_id)
);
CREATE INDEX IF NOT EXISTS entity_document_lookup ON entity_document (entity_id, kb, doc_date DESC);
CREATE INDEX IF NOT EXISTS entity_document_doc    ON entity_document (kb, doc);

CREATE TABLE IF NOT EXISTS entity_chunk (
    kb         TEXT NOT NULL,
    doc        TEXT NOT NULL,
    chunk_id   TEXT NOT NULL,
    entity_id  INTEGER NOT NULL REFERENCES entity(id) ON DELETE CASCADE,
    role       TEXT NOT NULL CHECK (role IN ('subject', 'mention')),
    source     TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 1.0,
    chunk_date TEXT,
    PRIMARY KEY (chunk_id, entity_id)
);
CREATE INDEX IF NOT EXISTS entity_chunk_lookup ON entity_chunk (entity_id, kb, chunk_date DESC);
CREATE INDEX IF NOT EXISTS entity_chunk_doc    ON entity_chunk (kb, doc);

-- Unified timeline events: pushed from ERP (origin='erp') or extracted overnight from docs (origin='document')
CREATE TABLE IF NOT EXISTS entity_event (
    id          INTEGER PRIMARY KEY,
    origin      TEXT NOT NULL CHECK (origin IN ('erp', 'document')),
    external_id TEXT,                           -- ERP idempotency key; NULL for document events
    kb          TEXT,                           -- set for document events; optional for ERP events
    doc         TEXT,
    chunk_id    TEXT,
    event_date  TEXT,                           -- YYYY-MM-DD
    date_source TEXT,                           -- erp, event, released, created, filename, indexed
    category    TEXT,                           -- sales_order, delivery, batch, complaint, milestone, ...
    summary     TEXT NOT NULL,
    quantity    REAL,                           -- ERP events: units ordered, produced, delivered, returned
    unit        TEXT,
    value       REAL,
    currency    TEXT,                           -- ISO 4217; set whenever value is
    status      TEXT,
    attributes  TEXT NOT NULL DEFAULT '{}',
    source_hash TEXT,                           -- document content_hash when extracted
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    UNIQUE (origin, external_id)
);
CREATE INDEX IF NOT EXISTS entity_event_doc  ON entity_event (kb, doc);
CREATE INDEX IF NOT EXISTS entity_event_date ON entity_event (event_date DESC);

CREATE TABLE IF NOT EXISTS entity_event_entity (
    event_id  INTEGER NOT NULL REFERENCES entity_event(id) ON DELETE CASCADE,
    entity_id INTEGER NOT NULL REFERENCES entity(id) ON DELETE CASCADE,
    PRIMARY KEY (event_id, entity_id)
);
CREATE INDEX IF NOT EXISTS entity_event_entity_lookup ON entity_event_entity (entity_id, event_id);

-- Reference numbers on ERP events (sales orders, batches) that bridge later documents to the event & its entities
CREATE TABLE IF NOT EXISTS entity_event_ref (
    event_id   INTEGER NOT NULL REFERENCES entity_event(id) ON DELETE CASCADE,
    ref        TEXT NOT NULL,
    ref_norm   TEXT NOT NULL,
    ref_type   TEXT,                            -- sales_order, batch, complaint_no
    match_mode TEXT NOT NULL DEFAULT 'any' CHECK (match_mode IN ('any', 'metadata_or_context', 'metadata_only')),
    PRIMARY KEY (event_id, ref)
);
CREATE INDEX IF NOT EXISTS entity_event_ref_norm ON entity_event_ref (ref_norm);

CREATE TABLE IF NOT EXISTS entity_brief (
    kb               TEXT NOT NULL,
    entity_id        INTEGER NOT NULL REFERENCES entity(id) ON DELETE CASCADE,
    summary          TEXT NOT NULL,
    citations        TEXT NOT NULL DEFAULT '[]',
    source_watermark TEXT NOT NULL,
    model            TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    PRIMARY KEY (kb, entity_id)
);

CREATE TABLE IF NOT EXISTS entity_job (
    id          TEXT PRIMARY KEY,
    kind        TEXT NOT NULL CHECK (kind IN ('link_doc', 'link_entity', 'summarize_doc', 'summarize_entity')),
    kb          TEXT,
    target      TEXT NOT NULL,                  -- JSON: {"kb": ..., "doc": ...} or {"entity_id": ...}
    state       TEXT NOT NULL CHECK (state IN ('queued', 'running', 'done', 'failed', 'cancelled')),
    error       TEXT,
    stats       TEXT NOT NULL DEFAULT '{}',
    created_at  TEXT NOT NULL,
    started_at  TEXT,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS entity_job_state    ON entity_job (state, kind, created_at);
CREATE INDEX IF NOT EXISTS entity_job_finished ON entity_job (finished_at);
```

## Implementation plan (incremental steps)

Each step lands as a small, independently testable change without altering
existing behaviour:

1. **Step 1 — Schema, token scopes & Master Data / ERP Event Push API**
   - Add entity tables to `lancy/db.py`, `entities:read` / `entities:write`
     scopes to `lancy/tokens.py`, core store in `lancy/entities.py`, and REST
     routes in `lancy/routes/entities.py` (types, entities, aliases, edges,
     bulk/snapshot with drop-guard, ERP events + references, explicit doc
     links, reconciliation `GET`).
   - Full unit tests (`backend/tests/test_entities_api.py`).
2. **Step 2 — Deterministic linking engine & OpenSearch chunk tagging**
   - Add `entities_subject` and `entities_mention` fields to `lancy/search.py`
     and the small `lancy-entities` lookup index.
   - Implement `lancy/entity_linker.py`: `match_mode` specificity rules,
     metadata + title + event-reference bridge + body share/confidence scoring,
     chunk-level tagging via OpenSearch updates, cleanup on document delete /
     re-index, and inline hook at end of document indexing.
   - Unit tests covering `M47119`, `123456_A_003`, bare numeric aliases with
     and without context words, multi-project docs, zero-entity docs, and ERP
     order/batch bridging (`backend/tests/test_entity_linker.py`).
3. **Step 3 — Entity & Timeline Queue + Night Window settings (backend + Admin UI)**
   - Add `lancy/entity_queue.py` (queue ops, night window config in
     `app_setting` with `mode`: `all` vs. `summarize_only`, background loop in
     `api.py`, manual "Run now" + pause/resume).
   - Add retroactive `link_entity` execution and Admin API endpoints.
   - Extend Administration → Queue UI with the **Entity & Timeline Queue**
     section and **Night Window** configuration panel.
4. **Step 4 — Entity-scoped retrieval, timeline API & `@` mention chat UI (Mode 1)**
   - Add `conversation.entities`, entity filter clauses in `lancy/answering.py`
     + `lancy/search.py`, `<entity_context>` injection for ERP events & brief,
     and `GET /api/v1/kbs/{kb}/entities/suggest` + `timeline` endpoints.
   - Add `@` mention autocomplete popover and entity scope chips in
     `frontend/src/components/composer.tsx` + chat header, plus the Entity
     Timeline view.
5. **Step 5 — Overnight LLM summarization (`summarize_doc` & `summarize_entity`)**
   - Implement guided JSON event extraction per `(kb, doc, entity)` and
     incremental per-`(kb, entity)` brief generation in `lancy/entity_summary.py`,
     wired into `entity_queue.py` under the night window.
6. **Step 6 — Mode 2 (later, once Mode 1 is validated)**
   - Add `find_entity`, `entity_timeline`, `related_entities` and entity-aware
     `search` tools to `lancy/agent.py` for unscoped open chat.

## Consequences

- Existing KBs, chats, filters, document scopes, intake jobs and tests keep
  working unchanged.
- No new containers or Python/JS dependencies are added.
- External ERP/PLM sync scripts push master data, aliases and ERP events on
  their own schedule, matching Lancy's push-only DMS intake model.
- Deterministic linking runs fast at ingest; heavy retroactive scans and LLM
  timeline synthesis stay inside the admin-controlled night window (with manual
  "Run now" for development and urgent runs).
- Precomputed briefs stay strictly per `(kb, entity)`, preserving KB access
  boundaries.
