# DMS intake API

How a DMS, or a sync job beside it, puts documents into Lancy and keeps them
current. Lancy never reads from the DMS: the pushing side sends each document
version with its metadata, and reconciles against what Lancy reports back.
The exact request and response schemas are in the OpenAPI schema,
[frontend/openapi.json](../frontend/openapi.json) (generated from the routes).

## Access

- Base URL: `https://<lancy host>/api/v1` (the TLS proxy forwards `/api/*`
  to the API).
- An **API token**, issued by an admin under Administration › API tokens,
  sent as `Authorization: Bearer lcy_…`. Give it the KBs it pushes to and the
  scopes `documents:write` (push, set invalid or valid, delete, cancel) and
  `documents:read` (list versions, jobs, related documents, indexed
  documents).
- A KB outside the token's KBs answers 404, as one that does not exist; an
  endpoint outside its scopes answers 403. The KB must exist (an admin
  creates it).

## Identity of a version

A version is named by three DMS values, each one URL path segment:
`doc_id` (the DMS document number), `revision`, `version` (within the
revision). Together they are unique and stable; Lancy keeps no other DMS
state.

- URL-encode each segment (`QM 0042` → `QM%200042`).
- A segment may not be empty, `.`, `..`, contain a control character, or
  contain `/` (refused with 404, also encoded as `%2F`). Map such IDs before
  pushing, the same way on every run.
- Revision and version labels are ordered naturally: `10` after `9`, `C`
  after `B`, `1.10` after `1.9`.

## Endpoints

| Method and path | Scope | What it does |
|---|---|---|
| `PUT /kbs/{kb}/documents/{doc_id}/revisions/{revision}/versions/{version}` | write | Push one version (file and metadata); queues an ingest job |
| `GET /jobs/{job_id}` | read | The job's state; a queued job's place in the queue |
| `POST /jobs/{job_id}/cancel` | write | Cancel a queued job at once, a running one within seconds |
| `GET /kbs/{kb}/documents` | read | The pushed versions, tombstones included; filtered, sorted and paged (below) |
| `PATCH /kbs/{kb}/documents/{doc_id}/revisions/{revision}/versions/{version}` | write | `{"invalid": true}` withdraws an indexed version; `false` restores it |
| `DELETE /kbs/{kb}/documents/{doc_id}/revisions/{revision}/versions/{version}` | write | Delete one version |
| `DELETE /kbs/{kb}/documents/{doc_id}` | write | Delete every version of a document |
| `GET /kbs/{kb}/documents/{doc_id}/related` | read | Documents linked to this one, either direction |
| `GET /kbs/{kb}/filters` | any | The KB's filter fields, each with `required` (a push must carry it) |
| `GET /kbs/{kb}/indexed` | read | Documents as the search index holds them, with chunk counts; paged (below) |
| `POST /kbs/{kb}/reindex` | write | Index the KB's versions again from their stored files (below) |

## Pushing a version

`PUT …/versions/{version}` as `multipart/form-data`:

| Field | Content |
|---|---|
| `file` | The file, with its file name in `filename=` (the extension decides the format; UTF-8 is fine). A part that names its file only in the RFC 5987 form `filename*=` (as some .NET clients do) is refused with 422 |
| `metadata` | JSON object, see below; default `{}` |
| `delete_previous` | `true` deletes the document's other versions once this one is indexed; default `false` |
| `source_ref` | The DMS's own reference of exactly this file, the one its download takes (PRO.FILE: the PDF's `urn:key:Document:<id>`, which changes with every version). Optional, up to 2000 characters, no control characters; in a KB with a document source it must fit the source (see Originals from the DMS) |

Formats: PDF, DOCX, XLSX, PPTX, ODT, ODS, ODP, EML (with its attachments,
recursively), MD, TXT. Any other extension is refused with 415; legacy
`.doc`, `.xls`, `.ppt`, RTF, HTML and `.msg` are not read. Up to 200 MB a file
(`MAX_UPLOAD_MB` on the API; 413 above).

Responses:

| Status | Body | Meaning |
|---|---|---|
| 202 | `{"job_id": "…", "unchanged": false, "metadata_updated": false, "same_file_as": []}` | Stored and queued; `same_file_as` names other documents' versions with the same file (indexed anyway, see Duplicates) |
| 200 | `{"job_id": null, "unchanged": true, "metadata_updated": false}` | This version holds this file and this metadata already: nothing to do |
| 200 | `{"job_id": null, "unchanged": true, "metadata_updated": true}` | Same file, other metadata: the metadata replaced the version's, on its passages at once, without indexing again |
| 200 | `{"job_id": null, "unchanged": true, "source_ref_recorded": true, …}` | Same file with a `source_ref` the version did not hold: the reference is recorded, nothing indexed again |
| 202 | `{"job_id": "<the waiting job>", "unchanged": false, …}` | The same file is queued or being indexed already: its job, no second one; `metadata_updated` when the metadata differed (the job's passages get the new metadata) |
| 404 | | No such KB, or not one of the token's |
| 413 / 415 | | File too large / format not read |
| 422 | `detail` | Bad IDs, metadata not a JSON object, `related` not a list of strings, a required field missing (`missing required metadata: …`), or a `source_ref` that is not one of the KB's document source |

"The same file" is decided by the SHA-256 of its bytes. A different file under
the same `doc_id`/`revision`/`version` replaces the version's content (indexed
again). A version deleted earlier can be pushed again.

### Metadata

`metadata` is one JSON object. Three kinds of keys:

**Fixed fields**: stored on every passage, shown with sources, and offered
as filters (Administration → Knowledge bases → Filters):

| Field | Content | Filter |
|---|---|---|
| `title` | The document's name (see The document's name below) | |
| `document_class` | The level above the document type | keyword |
| `document_type` | The type (SOP, 8D, specification, …) | keyword |
| `status` | The DMS's own status, as pushed. Informational: what Lancy treats as current is decided as below | keyword |
| `author` | | keyword |
| `document_created_at`, `document_released_at` | A date, `YYYY-MM-DD` | date: a range or years |
| `language` | The document's language as the DMS knows it, e.g. `de`. Lancy also detects each part's language itself (`detected_language`, a filter that cannot be required) | keyword |
| `external_url` | Link to the document in the DMS; readers get an "Open in DMS" link beside each source. Its scheme must be one the deployment allows (`EXTERNAL_URL_SCHEMES`, default `http,https`; add the DMS's own URL handler, e.g. `http,https,mydms`), else 422; `javascript:`, `data:` and `vbscript:` never. An http(s) link opens in a new tab, any other in place, for its registered handler | |

Send the fixed fields as strings. A field that is `null` is left out. The
dates are not checked at the push: a value the search index cannot read as a
date (`15.05.2025`) fails the version's job when its passages are written,
so send `YYYY-MM-DD` (a full ISO 8601 time is accepted too).

**`related`**: a list of DMS document IDs (strings) this document links to.
Replaced by each push of the document; `GET /kbs/{kb}/documents/{doc_id}/related`
lists the links in both directions. Anything else than a list of strings: 422.

**Anything else** goes into `extra`, stored as pushed (strings, numbers,
lists, nested objects). An admin can offer an `extra` key as a keyword filter
(`extra.<key>`, nested keys dotted: `extra.plant.site`).

Rules:

- Each push replaces the version's metadata as a whole: a field left out is
  removed.
- A change of metadata alone (a new DMS status, a corrected link) is a push
  of the same file with the new metadata; the file is not indexed again. A
  changed `title` is the exception: the name is part of each passage's
  embedding, so the version is indexed again (a re-index job; the response
  carries its `job_id` and `metadata_updated: true`). It stays searchable as
  it was meanwhile.
- A KB can require fields (its filters marked required; `GET /kbs/{kb}/filters`
  lists them). A push without one is refused with 422
  (`missing required metadata: …`).
- Do not put what readers must not see into metadata: every field is shown
  to every reader of the KB with the document's sources.

An example (a PRO.FILE PDF):

```json
{
  "title": "Reinigung Mischer KM 200",
  "document_class": "QM-Dokumente",
  "document_type": "Arbeitsanweisung",
  "status": "Released",
  "author": "jdoe",
  "document_created_at": "2024-03-04",
  "document_released_at": "2025-05-15",
  "language": "de",
  "external_url": "https://app.example.local/dmsview/000015680",
  "related": ["000015681"],
  "dms_class": "/Document/dokTypDokumentation/",
  "plant": {"site": "Thun"}
}
```

### The document's name

The `title` names the document; without one, the file name does
(underscores read as spaces). With a title, the file name follows it in
brackets, since DMS file names often carry the document number:
`Reinigung Mischer KM 200 (SOP-0042 Reinigung)`. The name is used

- in keyword search, as a field of its own with extra weight, so a question
  naming the document finds it even where its passages never say the name;
- in each passage's embedding and by the reranker, so passages of different
  documents with the same section text stay apart;
- by the LLM: every passage an answer is written from, and every document a
  batch analysis reads, is labelled with it.

## What Lancy treats as current

- The current version of a document is the highest revision, and within it
  the highest version, among those indexed and not invalid.
- Every other version is **superseded**: kept, left out of search and answers
  unless a user asks for superseded versions, then marked as such.
- A version **set invalid** (`PATCH … {"invalid": true}`) is kept but never
  current; the next highest valid version becomes current. Use it for a
  withdrawn document; `false` restores it.
- **Deleting** removes the version's passages from search and keeps its record
  as a tombstone (`status: "deleted"`) for the audit trail. Use it for what
  must not be found any more. The record holds the IDs, file name, metadata
  and dates; a pushed file kept in the intake folder stays there. An admin
  deletes many documents at once on the Documents page, by filter: queued and
  running ones are cancelled. Pushing a deleted version again indexes it
  again, so a document type to be kept out is left out on the pushing side.
- `delete_previous` on a push deletes the document's other versions after the
  new one is indexed (a DMS that keeps only the current version).

## Jobs

`GET /jobs/{job_id}`: `state` is `queued` (with `queued_ahead`, the jobs
the worker takes before it, across all KBs), `running` (with `step`:
`indexing`, then `superseding`; while a PDF is parsed, `pages_done` of
`pages_total`), `done`, `failed` (with `error`) or
`cancelled`. `reason` is `push` (a file pushed) or `reindex` (a stored file
indexed again). One worker indexes one version at a time: pushes first,
oldest first, then re-indexes, so re-indexing a KB never holds up what the
DMS pushes. An Office file takes seconds, a large scanned PDF minutes.
Admins see the whole queue on the administration's Queue page, and can stop
the ingest there: pushes are still accepted, but their jobs stay `queued`
until it is started again. A job over the time limit (`INGEST_JOB_TIMEOUT_S`,
90 minutes by default) is failed with `error` "JobTimeout: …", so that one
document does not hold up the rest. A
push the worker was running when it stopped is failed with `error`
"interrupted: …"; push the version again.

## Re-indexing

`POST /kbs/{kb}/reindex` with `{"everything": false}` queues a re-index job
for each version that is **stale** (indexed under another ingest profile:
an earlier Docling, other chunk settings, another embedder; the version's
`stale` field) or **failed**; `{"everything": true}` for every version that
is not deleted (a full re-index). The DMS sends nothing again: each version
is made anew from its stored metadata and, in this order, its cached parse
(only passages and embeddings are made again), its file kept or cached at
Lancy, or its file fetched from the KB's document source by `source_ref`. A
version with none of these fails with the reason in `error` and keeps its
passages; push it again. The Documents page of the administration shows
beforehand how many versions each applies to. A re-index brings no new
documents, newer versions or changed metadata, and no deleted version back.
Returns `{"queued": n}`; a version
queued already counts once.

During a re-index each version stays searchable as it was. Its job writes
the new passages, then removes those of the old ones that are not among
them, so the version never drops out of search and never holds two sets.
A re-index job does not change a version's `status` (it stays `indexed`, or
`invalid`), so `?status=pending` does not show it; follow the jobs, or
`?stale=true` until it is empty. A re-index that fails before writing leaves
the version as it was, with the reason in `error`; one that fails after
writing leaves no passages of the version and sets it `failed` (re-index
again to retry from the stored file).

After a Docling or PDF library (pypdfium2) upgrade: `python -m
lancy.parser_check` shows beforehand which documents will chunk
differently; after it, every version is stale and `reindex` brings them to
the new profile. A new vLLM image for the embedder does not make versions
stale: `python -m lancy.model_check` compares its vectors with the old
ones, and below a cosine of 0.999 `reindex` with `everything` embeds them
again.

## Duplicates

- The same file pushed again for the same version: nothing is indexed
  (`unchanged`); with other metadata, only the metadata changes.
- A version indexed again (a new file, a new title, a re-index) has its
  passages replaced, never added to.
- A version's passages exist once in the index, whatever was pushed how
  often.
- **The same file under several document IDs** (a certificate filed under
  two products) is indexed under each, so each keeps its own name and
  metadata and is found by them. Search shows their identical passages once:
  the best-ranked one, with the other documents in its `also_in`; the LLM
  is told the passage is also in them, and readers see "Also in". The push
  answers with `same_file_as` (the other versions with the same file), the
  version record carries the same list, and the event log records a
  "duplicate file" event, so an admin sees it.

## The version record

`GET /kbs/{kb}/documents` returns a list of versions. Each has:

| Field | Content |
|---|---|
| `kb`, `doc_id`, `revision`, `version` | Identity |
| `filename` | As pushed |
| `content_hash` | SHA-256 (hex) of the file: compare with the DMS file to decide whether to push |
| `source_ref` | The document source's reference of the file, as pushed; null without one. A new version in the DMS is a new reference, so comparing references finds new versions without downloading |
| `metadata` | As pushed |
| `status` | `pending` (queued or indexing), `indexed`, `failed`, `invalid`, `deleted` |
| `current` | `true` for the document's current version |
| `chunks` | Passages indexed; null before indexed |
| `error` | Why it failed (`cancelled` for a cancelled job) |
| `pushed_at`, `indexed_at`, `deleted_at` | UTC, ISO 8601 |
| `updated_at` | The last change of any kind: pushed, indexed, failed, cancelled, set invalid or valid, deleted, metadata replaced, became current or stopped being current |
| `checks` | The ingest quality checks: counts, a few samples, `warnings` (text in no passage, table cells missing, garbled characters, odd passage sizes); null before indexed |
| `profile`, `profile_id` | The ingest profile it was indexed under (Docling and docling-core versions, chunk settings, tokenizer, PDF backend, table reader, embedder) and its short ID |
| `stale` | Indexed (or invalid) under another profile than the current one: re-index it |
| `same_file_as` | Other documents' versions (`doc_id/revision/version`, not deleted) with the same file (see Duplicates) |
| `related` | Linked document IDs |
| `doc` | The path its passages carry in the index |

## Originals from the DMS

A KB keeps every pushed file by default: the citation viewer shows it, and a
re-index reads it. An admin can instead let the KB fetch its originals from a
**document source** (Administration → Knowledge bases → Originals; the
sources are configured in the `DOCUMENT_SOURCES` file, see
[ADR 0003](adr/0003-originals-from-the-dms.md)). Then:

- a push with `source_ref`: once its version is indexed, the pushed file
  moves into the originals cache and leaves the intake folder;
- a push without one (a file from outside the DMS, such as intranet pages
  under an ID of your own) keeps its file, as in any other KB;
- the viewer and a re-index use the cached file, and fetch it from the DMS by
  `source_ref` when it is not cached (a re-index only when the parse cache
  does not hold its parse);
- a fetched file must be byte for byte the pushed one (its SHA-256): a file
  that changed in the DMS is never shown with the passages' page positions.

Versions pushed before the KB had a source keep their files. To record their
references, push them again with `source_ref`: the same file with a new
reference is recorded without indexing again, and its kept file moves into
the cache.

## Listing and polling

`GET /kbs/{kb}/documents` takes, all optional and combinable:

| Parameter | Effect |
|---|---|
| `doc_id` | The versions of one document |
| `status` | Comma-separated: `pending`, `indexed`, `failed`, `invalid`, `deleted` |
| `current` | `true`: only each document's current version; `false`: all others |
| `stale` | `true`: only versions indexed under an earlier ingest profile; `false`: only current ones |
| `since` | ISO 8601 time (without a zone: UTC): only versions whose `updated_at` is later |
| `sort` | `doc_id` (default): by document, then revision and version in natural order; `updated`: oldest change first |
| `limit` | At most this many (1 to 1000); without it, all |
| `cursor` | Continue after the previous page: the value of its `X-Next-Cursor` response header |
| `filters` | JSON metadata filter, as the KB offers (a queued or failed version matches by its pushed metadata; deleted ones never) |

Paging: a response with more to come carries the `X-Next-Cursor` header;
pass it as `cursor` with the same other parameters for the next page. The
last page has no such header. A cursor is opaque, and belongs to its `sort`
(422 with another).

`GET /kbs/{kb}/indexed` pages the same way (`limit` 1 to 10,000, `cursor`,
`X-Next-Cursor`; a page at the very end can come back empty); without
`limit` it returns every document.

Polling patterns:

- **What is still in progress:** `?status=pending`.
- **What changed since the last run:** `?since=<time of the last run>&sort=updated`,
  paged. Keep the `updated_at` of the last row as the next run's `since`.
- **What failed:** `?status=failed` (with `error` and `checks`).
- **The current state of the KB:** `?current=true`.
- **One job:** `GET /jobs/{job_id}` until `done`, `failed` or `cancelled`.

## A sync job against it

1. `GET /kbs/{kb}/filters` once: the fields every push must carry.
2. `GET /kbs/{kb}/documents?limit=1000`, paged: Lancy's state, by
   (`doc_id`, `revision`, `version`).
3. For each version in the DMS that should be searchable: push when Lancy
   has no record of it, its `status` is `failed` or `deleted`, its
   `content_hash` differs from the file's SHA-256, or its `metadata` differs
   from what the DMS has now (a metadata-only push indexes nothing again).
   Skip it otherwise.
4. For each version withdrawn in the DMS: `PATCH … {"invalid": true}`; for
   each that must disappear: `DELETE`.
5. Do not wait on each job: push all, then poll
   `GET /kbs/{kb}/documents?status=pending` until it is empty; then report
   `?status=failed&since=<the sync's start>` with each `error`, and the
   `checks.warnings` of what was indexed since the start.

A push is idempotent: the same file again returns `unchanged` (or the waiting
job), so a sync can run again after any interruption.

[examples/push_document.py](../examples/push_document.py) pushes one file with
its metadata and follows its job.

## Limits

- The DMS `status` field is information for readers and filters; it does not
  withdraw a version. To withdraw one, set it `invalid`.
- One worker: a first load of thousands of documents runs for hours; later
  syncs push only what changed.
- A change of the embedding model needs more than a re-index: during it the
  index would hold vectors of two models, which do not compare. It needs a
  second index, swapped in when complete (not built).
- No callbacks: the pushing side polls (see Listing and polling).
