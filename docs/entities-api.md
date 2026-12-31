# Master-data & Entity Sync API

How an external ERP/PLM sync script pushes master-data objects (such as
projects, sold part numbers, and customers) and ERP timeline events into Lancy,
so Lancy links documents across knowledge bases, builds object timelines and
overnight context briefs, and powers `@` scoping in chat.

Lancy never reads from the ERP directly: the sync job pushes master data and
events idempotently and reconciles against what Lancy reports back. The exact
request and response schemas are in [frontend/openapi.json](../frontend/openapi.json)
(and interactively at `https://<lancy host>/docs`). Design rationale:
[docs/adr/0005-master-data-entity-graph.md](adr/0005-master-data-entity-graph.md).

## Access

- Base URL: `https://<lancy host>/api/v1` (the TLS proxy forwards `/api/*` to
  the API).
- An **API token**, issued by an admin under **Administration → API tokens**,
  sent as `Authorization: Bearer lcy_…`:
  - `entities:write` — register entity types, push/update/deactivate entities,
    push ERP events, set explicit document-entity links.
  - `entities:read` — list entity types, list/inspect entities and events,
    query entity timelines.
- Master-data objects and entity types are **global** across KBs, while
  document links, chunk tags, extracted document events, and context briefs
  are strictly **per KB** (respecting each KB's read groups).
- Admin browser sessions can also call these endpoints directly.

## First-time rollout on an existing KB

No re-indexing or re-embedding of existing documents is required:

1. **Upgrade and restart Lancy.** On startup, Turso creates the `entity_*`
   tables automatically, and OpenSearch adds `entities_subject` and
   `entities_mention` to the existing index mapping in place plus creates
   `<index>-entities`.
2. **Configure Job settings first** (**Administration → Job settings**):
   - Enable the night window (e.g. `22:00–06:00`, `Europe/Zurich`).
   - Keep **Scope** on *All entity queue work only during the night window
     (recommended)* so bulk retroactive scans and overnight LLM summarization
     never compete with daytime users.
   - Choose the **Context brief language** (`Auto`, `Deutsch`, `English`,
     `Français`, or `Italiano`).
3. **Create a sync API token** with `entities:write` and `entities:read`.
4. **Register entity types** (`PUT /entity-types/{type}`), e.g. `customer` and
   `project`.
5. **Map DMS metadata fields** (optional, strongly recommended): either pass
   `metadata_fields` when registering the type, or map fields visually under
   **Administration → Knowledge bases → `<KB>` → Filters → Entity**, which
   shows every metadata field present on that KB's documents and how many
   documents carry it.
6. **Push a small pilot batch first** (e.g. 10–20 projects), inspect their
   timelines (`/entities/project/<key>?kb=<kb>`), confirm `key_pattern`,
   `context_words`, and `metadata_fields` link cleanly with zero false
   positives, and then push the full catalog.

Push order matters so relations and event references resolve on the first pass:
**entity types → customers → projects → ERP events**.

## Endpoints

| Method and path | Scope | What it does |
|---|---|---|
| `PUT /entity-types/{type}` | `entities:write` | Register or update a master-data type |
| `GET /entity-types` | `entities:read` / user | List registered entity types |
| `PUT /entities/{type}/{key}` | `entities:write` | Create or update one master-data object (with aliases & relations) |
| `POST /entities/{type}/bulk` | `entities:write` | Bulk upsert (`mode: "upsert"`) or full snapshot (`mode: "snapshot"`) |
| `DELETE /entities/{type}/{key}` | `entities:write` | Soft-deactivate one object (`active = false`, historical links preserved) |
| `GET /entities/{type}` | `entities:read` / user | List entities of a type (supports `q`, `active_only`, `limit`, `offset`) |
| `GET /entities/{type}/{key}` | `entities:read` / user | Inspect one entity, its aliases, relations and attributes |
| `POST /entity-events/bulk` | `entities:write` | Idempotently upsert ERP events (orders, deliveries, batches, RMAs) |
| `DELETE /entity-events/{external_id}` | `entities:write` | Delete an ERP event by its `external_id` |
| `GET /entities/{type}/{key}/events` | `entities:read` / user | List ERP and/or document-extracted events for an entity |
| `PUT /kbs/{kb}/documents/{doc_id}/entities` | `entities:write` | Explicitly pin entities to a document (`source: "api"`, preserved across re-links) |
| `GET /kbs/{kb}/entities/suggest` | user | Fast prefix/fuzzy `@` mention autocomplete within `kb` |
| `GET /kbs/{kb}/entities/{type}/{key}/timeline` | user | Full KB-scoped timeline (master data, brief, events, linked docs) |
| `POST /admin/kbs/{kb}/entities/summarize` | admin | Queue event extraction & brief refreshes for all linked docs/entities in `kb` |
| `POST /admin/entity-queue/run-now` | admin | Drain queued entity jobs immediately outside the night window |

URL-encode `{key}` when it contains special characters. Entity `{type}` names
are lowercase slugs (`^[a-z][a-z0-9_-]{0,31}$`).

## 1. Registering entity types

`PUT /api/v1/entity-types/{type}`:

```json
{
  "label": "Project",
  "description": "Sold part number / project ID",
  "key_pattern": "^(M\\d{5}|\\d{6}_[A-Z]_\\d{3})$",
  "context_words": ["Projekt", "Project", "Art.", "Artikel", "Article", "Part", "Teil"],
  "metadata_fields": ["extra.project_id"]
}
```

| Field | Meaning |
|---|---|
| `label` | Human-readable display name shown in `@` suggestions, timelines, and admin UI |
| `description` | Short description of what the type represents |
| `key_pattern` | Optional regex enforced on every entity `key` pushed under this type (`422` if violated) |
| `context_words` | Words that must appear within ±45 characters of any key or alias whose `match_mode` is `"metadata_or_context"`. Avoid generic words like `Nr.` or `Meldung` so unrelated ticket or DIN numbers never false-match |
| `metadata_fields` | Document metadata paths checked with highest priority (always linked as `role: "subject"`). Fixed intake fields use their plain name (`doc_id`); custom fields pushed in intake `metadata` live under `extra.<key>` (e.g. `extra.project_id`, `extra.projektnummer`). Also editable visually under **Administration → Knowledge bases → Filters → Entity** |

## 2. Pushing master-data objects

### Single upsert

`PUT /api/v1/entities/project/M47119`:

```json
{
  "label": "Valve Housing Titanium",
  "status": "active",
  "match_mode": "any",
  "aliases": [
    {"alias": "47119", "kind": "short_no", "match_mode": "metadata_or_context"},
    {"alias": "HMT-9920-V2", "kind": "customer_part_no", "match_mode": "any"}
  ],
  "attributes": {
    "material": "Titanium Grade 23",
    "drawing_index": "C"
  },
  "relations": [
    {"rel": "FOR_CUSTOMER", "target_type": "customer", "target_key": "C-1040"}
  ],
  "active": true
}
```

### Bulk sync (`upsert` vs. `snapshot`)

`POST /api/v1/entities/{type}/bulk`:

```json
{
  "mode": "upsert",
  "max_drop_percent": 10,
  "items": [
    {
      "key": "M47119",
      "label": "Valve Housing Titanium",
      "status": "active",
      "match_mode": "any",
      "aliases": [
        {"alias": "47119", "kind": "short_no", "match_mode": "metadata_or_context"},
        {"alias": "HMT-9920-V2", "kind": "customer_part_no", "match_mode": "any"}
      ],
      "attributes": {"material": "Titanium Grade 23"},
      "relations": [{"rel": "FOR_CUSTOMER", "target_type": "customer", "target_key": "C-1040"}]
    }
  ]
}
```

- **`mode: "upsert"`**: Creates or updates only the objects in `items`. Unchanged objects are skipped without queueing re-link jobs.
- **`mode: "snapshot"`**: Upserts `items` and soft-deactivates (`active = false`) any active objects of that type missing from `items`. As a safety rail against a truncated or empty ERP export, Lancy refuses the request with **`409 Conflict`** if more than `max_drop_percent` (default `20`, recommended `10`) of currently active objects would be deactivated.
- Response reports `{"created": …, "updated": …, "unchanged": …, "deactivated": …, "unresolved_relations": […]}`. Any target referenced in `relations` that does not exist yet is listed under `unresolved_relations` (push customers before projects to avoid this).

### Choosing `match_mode` for keys and aliases

| `match_mode` | When to use it |
|---|---|
| `"any"` | Structured, low-collision codes (`M47119`, `123456_A_003`, `HMT-9920-V2`, `C-1040`, distinctive company names like `"Helvetia MedTech"`). Matched in metadata, titles, filenames, and document text |
| `"metadata_or_context"` | Bare short numbers or ambiguous legacy IDs (`47119`, `123456`). Matched unconditionally in mapped `metadata_fields`, and in text **only** when one of the type's `context_words` appears within ±45 characters. Compound codes like `SUP-47119` or `CH-47119` never split to match |
| `"metadata_only"` | Very short or generic identifiers (e.g. 3-digit codes) that should only ever link via DMS metadata fields, never free-text scanning |

## 3. Pushing ERP timeline events

`POST /api/v1/entity-events/bulk` pushes dated business transactions (sales
orders, production batches, deliveries, RMAs) so they appear on the entity's
timeline, enter `@`-scoped answers as citable `entity:<type>:<key>` sources,
and bridge documents (like 8D or complaint reports) that mention only an order
or batch number instead of the part number.

```json
{
  "items": [
    {
      "external_id": "SO-2025-88412",
      "event_date": "2025-05-12",
      "category": "sales_order",
      "summary": "200 pcs of M47119 ordered by Helvetia MedTech AG",
      "quantity": 200,
      "unit": "pcs",
      "value": 88000,
      "currency": "CHF",
      "entities": [
        {"type": "project", "key": "M47119"},
        {"type": "customer", "key": "C-1040"}
      ],
      "references": [
        {"ref": "SO-2025-88412", "ref_type": "sales_order", "match_mode": "any"}
      ]
    },
    {
      "external_id": "RMA-2025-019",
      "event_date": "2025-08-11",
      "category": "rma",
      "summary": "38 pcs of M47119 returned by Helvetia MedTech AG, valve bore undersized",
      "quantity": 38,
      "unit": "pcs",
      "entities": [
        {"type": "project", "key": "M47119"},
        {"type": "customer", "key": "C-1040"}
      ],
      "references": [
        {"ref": "RMA-2025-019", "ref_type": "rma"},
        {"ref": "SO-2025-88412", "ref_type": "sales_order"},
        {"ref": "B-2025-041", "ref_type": "batch"}
      ]
    }
  ]
}
```

- **`external_id`** makes pushes idempotent: re-sending unchanged events is a
  no-op; changing `summary`, `event_date`, `entities`, or `references` updates
  the event and queues retroactive re-linking for the affected entities.
- **`event_date`** is the day the event happened: ordered, delivered, returned
  or invoiced.
- **`quantity`** and **`unit`**, **`value`** and **`currency`** (optional): what
  was ordered, produced, delivered or returned, as numbers. A `unit` needs a
  `quantity`; `value` and `currency` (ISO 4217, such as `CHF`) go together.
  `summary` stays the text people and the LLM read, so keep the quantity in it;
  the numbers are not passed to the LLM.
- **`category`**: these are named in the UI and counted. Any other is kept and
  shown as pushed, but counts in no total.

  | `category` | Counts as |
  |---|---|
  | `sales_order` | an order |
  | `production_batch` | - |
  | `delivery` | quantity delivered |
  | `rma` | quantity returned |
  | `complaint` | - |
  | `invoice` | sales |
  | `credit_note` | sales, deducted |

- **Years**: the timeline returns `years`, for every year from the first entry
  to the last (empty ones too): the number of ERP events, documents, extracted
  events and orders; `quantities` per unit, delivered less returned; `sales`
  per currency, invoiced less credited. Each event counts in its own year, so a
  return can fall in a later year than its delivery. The category gives the
  direction: push returns and credit notes as positive amounts (a minus sign is
  ignored). `without_quantity` counts the deliveries and returns that carry no
  quantity. `from_year` and `to_year` narrow the events and documents returned,
  not `years` and the counts.
- **Sales figures** are left out unless an admin turns them on (**Administration
  → Entities**), since Lancy is no sales report. While they are off, invoices,
  credit notes and every event's `value` are accepted and stored, but no
  response, answer or context brief contains them. An amount written into the
  `summary` or `attributes` of another event is not recognised: keep it out of
  them.
- **Orders with several lines**: push one event per line, each with its own
  `external_id` (`SO-2025-88412-10`) and the order number as a reference with
  `ref_type: "sales_order"`, by which the lines count as one order. An event
  with a quantity or value and two entities of the same type is refused
  (`422`), since each would count the whole amount as its own.
- **`kb`** (optional): omit or set `null` for global ERP events visible on any
  KB where the user can read that entity, or set a KB name to restrict a
  sensitive event (e.g. margin notes) to one KB only.
- **`references`**: order, batch, delivery-note, or RMA numbers extracted from
  documents to link them transitively to `entities` (even when the document
  never mentions the project key). Use `"match_mode": "metadata_or_context"` for
  bare numeric batch IDs.

## 4. How retroactive linking & overnight summarization work

When you push entities or ERP events:

1. **Automatic retroactive linking:** Every created or updated entity (and
   every entity whose ERP event references changed) automatically queues a
   `link_entity` job in **Administration → Queue → Entity & timeline**.
2. **Night window execution:** During the configured night window (or
   immediately when an admin clicks **Run now**), `link_entity` searches
   OpenSearch across your existing KB(s) for candidate documents matching the
   entity's key, aliases, mapped metadata fields, or ERP references, writes
   `entity_document` / `entity_chunk` rows, and updates `entities_subject` /
   `entities_mention` on chunks in place (**without re-embedding**).
3. **Automatic event extraction & context briefs:** Every newly linked document
   queues a `summarize_doc` job (extracting dated timeline events from its
   chunks), which in turn queues `summarize_entity` to build or refresh the
   per-KB Markdown context brief. Both stages hash their inputs
   (`source_hash` / `source_watermark`) so unchanged documents and entities skip
   LLM calls.
4. **Future DMS pushes:** When new documents arrive through the [DMS intake
   API](intake-api.md), deterministic linking runs inline right at ingest so
   the document is immediately findable under `@<key>`; only LLM summarization
   waits for the night window.

If you change **Context brief language** under **Administration → Job settings**
and want to refresh existing briefs across a KB, click **Refresh briefs** under
**Administration → Entities** (or call `POST /api/v1/admin/kbs/<kb>/entities/summarize`),
and either wait for the next night window or click **Run now** on
**Administration → Queue → Entity & timeline**.

## 5. Minimal Python sync script

A complete end-to-end reference script is in [eval/push_entities.py](../eval/push_entities.py).
A minimal nightly ERP sync looks like:

```python
import os
import httpx

BASE = os.environ["LANCY_URL"].rstrip("/") + "/api/v1"
HEADERS = {"Authorization": f"Bearer {os.environ['LANCY_TOKEN']}"}

with httpx.Client(base_url=BASE, headers=HEADERS, timeout=60) as c:
    # 1. Idempotently ensure entity types exist
    c.put("/entity-types/customer", json={
        "label": "Customer",
        "description": "ERP customer master",
        "key_pattern": r"^C-\d{4,}$",
        "context_words": ["Kunde", "Customer"],
        "metadata_fields": ["extra.customer_id"],
    }).raise_for_status()

    c.put("/entity-types/project", json={
        "label": "Project",
        "description": "Project / sold part number",
        "key_pattern": r"^(M\d{5}|\d{6}_[A-Z]_\d{3})$",
        "context_words": ["Projekt", "Project", "Art.", "Artikel", "Part", "Teil"],
        "metadata_fields": ["extra.project_id"],
    }).raise_for_status()

    # 2. Push customers first, then projects (so FOR_CUSTOMER resolves immediately)
    r = c.post("/entities/customer/bulk", json={"mode": "upsert", "items": customers})
    r.raise_for_status()
    print("customers:", r.json())

    r = c.post("/entities/project/bulk", json={"mode": "snapshot", "max_drop_percent": 10, "items": projects})
    r.raise_for_status()
    print("projects:", r.json())

    # 3. Push recent ERP events (idempotent by external_id)
    r = c.post("/entity-events/bulk", json={"items": recent_erp_events})
    r.raise_for_status()
    print("events:", r.json())
```

## Troubleshooting

| Symptom | Likely cause & fix |
|---|---|
| `409 Conflict` on `POST /entities/{type}/bulk` | Snapshot drop guard triggered (`deactivated > max_drop_percent`). Check whether the ERP export was empty/partial before raising `max_drop_percent` |
| `422 Unprocessable Entity` on entity push | `key` does not match the entity type's `key_pattern`, or `type` slug is invalid |
| `unresolved_relations` non-empty | Target entity did not exist yet when the relation was pushed — push `customer` before `project` (or re-push after targets exist) |
| Documents with DMS `project_id` metadata are not linking | Check the exact field path under **Administration → Knowledge bases → Filters** (custom intake fields are prefixed with `extra.`, e.g. `extra.project_id`), map it to the entity type in the **Entity** column, and click **Save** |
| False-positive links on bare numbers (e.g. `47119`) | Set `match_mode: "metadata_or_context"` on bare numeric keys/aliases and ensure `context_words` does not include generic words like `Nr.` or `Meldung` |
| Entity jobs stay queued during the day | Expected when Night Window is enabled (`mode: "all"`). Watch **Administration → Queue → Entity & timeline** or click **Run now** to drain immediately |
