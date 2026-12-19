# ADR 0003: Originals fetched from the DMS when needed

Status: accepted, built (19.12.2026). Checked against PRO.FILE profiletest
(the PDF's key downloads exactly its `docfileSize`; hash check, cache). The
decisions below are as built; "Changes while building" lists where they
differ from the proposal of 16.12.2026.

## Context

Every pushed document version is kept as a file on the Lancy host
(`INTAKE_DIR/<kb>/<doc_id>/<revision>/<version>/<file>`), next to the copy
the DMS keeps. The storage is doubled for no gain to the reader. A deployment
would rather keep the files in the DMS alone and fetch one when it is needed.

What reads the stored file today:

| Reader | What for | Needs the bytes |
|---|---|---|
| Ingest worker | Parse and chunk a version just pushed | Yes, once; the push brings them |
| Citation viewer (`/kbs/{kb}/file`) | Show the PDF, download the original | Yes, each time it is opened |
| Parsed view (`/kbs/{kb}/parsed`) | Show a non-PDF as Docling parsed it | Only for the parse cache's key (below) |
| Re-index (`/kbs/{kb}/reindex`, a metadata change that re-embeds) | Chunk again | Yes; from the parse cache when it holds the parse, else parse again |
| Page boxes backfill (`lancy.boxes`) | Chunk again for boxes added later | Yes |

Where the yellow quotes come from:

- The **page boxes** of each chunk are stored in the index at ingest
  (`boxes`, page fractions), not read from the file when shown.
- The **quote** is found in the browser: pdf.js renders the PDF and builds
  its text layer, and the viewer finds the quote's words within the chunk's
  boxes.

So highlighting works with any copy of the PDF that is **byte for byte the
file that was indexed**. Lancy knows which one that is: every version's
SHA-256 is in the app database (`document_version.content_hash`), stored
when it was pushed.

The parse cache is keyed by a hash of the file's bytes with the parser's
versions (`parsing._cache_key`), so reading a parse from it needs the file.

**The neighbouring app's DMS viewer** (`../app`, `docs/DMS_VIEWER.md`) shows
PRO.FILE PDFs without storing them: on each view it searches PRO.FILE by
document number (`ExecuteCollectionQuery`, every version of every chain
under the number), picks the newest PDF by a rule, and streams
`DownloadFileAttachment` by that hit's key through to the browser. Basic auth
over plain HTTP for now, HTTPS planned; a short browser cache revalidated by
ETag; every view logged. Its hard part is access: anyone allowed to use the
viewer could open any number the service account sees.

Lancy's case is narrower in the two places that are hard there:

- **Which file.** Lancy wants the exact version it indexed, not the newest
  one, and it can know that version's key in the DMS: the push can bring it.
  No search and no selection rule.
- **Access.** Lancy serves only documents in its index, to readers of their
  KB (`readable_kb`, `search.has_document`). The reference comes from
  Lancy's own record, never from the request, so a guessed number fetches
  nothing.

## Decision

### Where originals come from: a document source per KB

The deployment names its document sources in a YAML file
(`DOCUMENT_SOURCES`, mounted read-only; `examples/document-sources.yaml`).
Each KB either keeps its pushed files (the default, as before) or names one
of those sources (Administration → Knowledge bases → Originals, or `PUT
/api/v1/admin/kbs/{kb}/document-source`). In a KB with a source, a pushed
file with a reference (below) is kept only until its version is indexed,
then moved into the originals cache (below); whenever bytes are needed (the table above) and the
file is not cached, it is fetched from the DMS by the version's reference.
Versions pushed before keep their stored files: whatever finds an original
looks for a stored file first, then the cache, then the source.

Corpus ingests (the eval) keep reading `CORPUS_ROOT` either way.

### The push brings the DMS's reference

A pushed version may carry `source_ref`: the DMS's own identifier of exactly
this file, the one its download call takes, not a hash (PRO.FILE: the PDF
entity's id, `urn:key:Document:<id>`, as `DownloadFileAttachment` takes it;
a REST DMS: a file id or a download URL). Whatever pushes the version has
just read it from the DMS, so it normally holds that id. Lancy stores it opaque in `document_version.source_ref`,
checked for length, characters (no control characters) and, when the source
sets one, its `source_ref_pattern`. In a KB with a source a push without
`source_ref` keeps its file, as in a KB without one: a file from outside the
DMS (intranet pages under an ID of their own) can share the KB, and a
version Lancy could not fetch again never loses its original. The same file pushed again with a reference the version
does not hold records it without indexing again, and moves the kept file
into the cache: that is how versions pushed before get their reference.

### Fetching: one templated request, configured, not coded

How to fetch a file from a DMS is configuration: a request template per
named source in the `DOCUMENT_SOURCES` file, for example PRO.FILE:

```yaml
sources:
  profile:
    title: PRO.FILE
    request:
      method: POST
      url: "{base}/Procad/Profile/AppServer/rest/{tenant}/secure/Procad.ProfileNT.Services.MobilityService.IMobilityService/DownloadFileAttachment"
      headers: {X-AppId: de.companyname.app1, Accept-Language: de}
      json: [{key: "{source_ref}"}]
    values: {base: "http://PROCADAPP", tenant: profile}
    auth: {basic: {username_env: DMS_USERNAME, password_env: DMS_PASSWORD}}
    source_ref_pattern: "urn:key:Document:[0-9]+"
    allow_http: true
```

and a REST DMS with a token:

```yaml
sources:
  rest-dms:
    request:
      method: GET
      url: "https://dms.example.com/api/files/{source_ref|url}/content"
    auth: {bearer: {token_env: DMS_TOKEN}}
```

The served type follows the version's file name, so a DMS answering
`application/octet-stream` (PRO.FILE does) needs nothing more.
`python -m lancy.originals check <source> <source_ref> [--sha256 …]`
fetches one file with a source and prints its size and hash: the check of a
new configuration.

- **Placeholders**: `{source_ref}`, `{doc_id}`, `{revision}`, `{version}`,
  `{filename}` from Lancy's record, and the template's own `values`. Each is
  escaped for where it stands: inside a JSON body as a JSON string (the body
  is built as data, never as text), in a URL path segment percent-encoded
  (`|url`), in `params` (the query string) as data. Headers take the
  source's `values` only. Nothing from the reader's request reaches the
  template.
- **Auth**: none, basic, bearer, or a header with a key; secrets only from
  environment variables named in the file, never in it, never in a log or an
  error message.
- **One request per file.** A DMS that needs a search first (the neighbouring
  app's case, which asks for the newest PDF of a number) is served by putting
  the key into the push instead.
- **No new dependency.** The request is `httpx`, which the backend has. The
  declarative frameworks that exist (Airbyte's low-code connectors, dlt's
  `rest_api` source) are built to extract records from many paged endpoints
  into a destination; neither fits a single on-demand download, and either
  would bring a large dependency for one request.

### HTTP and HTTPS

Both work. HTTPS verifies certificates, against the system store or the
source's `ca_bundle` for an internal CA. Plain HTTP with credentials (basic,
bearer, a key header) sends them in clear text, so it is refused at startup
unless the source sets `allow_http: true`, and then logged as a warning at
startup, as the neighbouring app does with Basic over HTTP. A source file
that cannot be used (an unknown placeholder, a credential variable not set)
stops the API and the worker at their start. Timeouts: `timeout_s` until the
answer starts, `read_timeout_s` between blocks of the download. A redirect is
not followed; a `401` or `403` is not retried, so a wrong password does not
lock the DMS account; a `502`, `503`, `504` or a network error is retried
once. An error message keeps the first line of the DMS's message (PRO.FILE's
`Message`, without its stack trace) and never a credential.

### Every fetched file is checked against its hash

A file fetched from the DMS is checked against the version's
`content_hash` before it is served or parsed. On a mismatch (the DMS
re-rendered the PDF, or the reference points elsewhere now) the file is not
served: the viewer falls back to the parsed view with a note that the
original in the DMS has changed since it was indexed, and the event is
logged (event kind `original`, outcome `changed`). Without this, the stored
boxes would mark the wrong places on the pages.

Checking needs the whole file before the first byte goes out, so fetched
files go into a **bounded local cache** (`ORIGINALS_CACHE_DIR`), keyed by
their SHA-256 (with the file name's suffix, which Docling reads the format
from). Keyed by content, a cached file cannot go stale, so it may stay long:
a file unused for `ORIGINALS_CACHE_DAYS` (180) goes, and the least recently
used go first while the cache is over `ORIGINALS_CACHE_MAX_GB` (20). A pushed
file, once indexed, moves into the same cache, so the first views after a
push need no download, and a document nobody opens leaves the host after the
180 days. Use is the file's modification time, touched on every read, so the
API and the worker share the cache without the app database. The first view
of a document not cached waits for its download; every view after it is
served from disk, with HTTP range requests for pdf.js. The administration
shows the sources, the cache (files, size, oldest use, per KB) and can empty
it. A deleted KB's cached files go with it, unless another KB holds the same
file. The cache is a working set, not a second copy of the DMS.

### The parse cache keyed by the file's hash

The parse cache's key becomes the file's SHA-256 with the parser's versions
(instead of a hash over the bytes themselves), so the parsed view and a
re-index find a parse by the version's stored `content_hash` without fetching
the file; a re-index fetches only when the parse cache misses. Existing
entries are migrated lazily: looked up while the file is there, an entry
under the old key is renamed to the new one. A KB that switches to a source
keeps its stored files until they are released, so its entries migrate on
their next use.

### Failure

The DMS unreachable: the viewer shows the parsed view, where the parse cache
holds the document, with a note that the original cannot be fetched now;
answers, search and the parsed view do not need the DMS. A re-index that
cannot fetch a version's file fails that job, which can be retried; the
version keeps its index meanwhile.

## Consequences

- No second copy of the DMS on the Lancy host; the parse cache and a bounded
  working set of recently viewed files stay.
- The viewer's first open of a document waits for the DMS, every view
  depends on it being reachable, and the DMS sees one download per first
  view.
- A re-index or a parser upgrade downloads every version again from the DMS,
  in the background, at its pace; versions the DMS no longer holds keep
  their index but cannot be parsed again.
- Highlights stay exact, because a file whose bytes differ is never shown
  with the stored boxes.
- A new DMS is a configuration file, as long as one request with the
  version's key fetches its file.

## Changes while building

- **Per KB, not per deployment.** `DOCUMENT_SOURCE=stored|dms` became named
  sources in one file and a choice per KB, so one deployment can serve a
  KB from PRO.FILE and keep files for another.
- **The cache holds the pushed file too, and keeps files long.** Keyed by
  content, so 180 days unused by default instead of a short working set; the
  pushed file moves into it at indexing instead of being deleted.
- **Settings renamed** to the per-source file: `allow_http` and `ca_bundle`
  per source instead of `DOCUMENT_SOURCE_ALLOW_HTTP` and
  `DOCUMENT_SOURCE_CA_BUNDLE`; no `response.content_type`.
- **The parse cache migrates lazily** instead of by a one-off migration.
- **The version list returns `source_ref`**, so a sync finds new DMS
  versions by their reference without downloading.
- **A push without a reference is kept, not refused** (proposed: 422), so a
  KB can hold files from outside the DMS next to the DMS's own.

## Open questions

1. **The reference in the push.** Can the integration that pushes to Lancy
   send the DMS's id of the file it pushes (PRO.FILE: the PDF entity's
   `urn:key:Document:<id>`, not a hash)? The stable document id (Lancy's
   `doc_id`) is not enough on its own: asked by it, the DMS answers with the
   latest released PDF, which for a superseded version, or a newer release
   Lancy has not indexed yet, is another file. The hash check would refuse
   it, and that version's original would be lost to the viewer. With the
   file's id saved at ingestion, one request fetches exactly the file that
   was indexed; without it, a search by document id has to match the
   revision and version, not take the newest.
   *Decided:* the push carries it. Our sync, still to be built (a Prefect
   flow), reads each PDF hit's key in the search it already makes; on
   profiletest the PDF's key downloads exactly the file.
2. **Re-rendered PDFs.** Does the DMS ever regenerate a released version's
   PDF (the job server rendering again)? Then the hash check rejects it, and
   the version needs pushing again to be shown on its pages.
3. **Pull instead of push.** With a reference and a source, the push could
   carry metadata only and Lancy fetch the file itself. Simpler for the DMS
   side, one more dependency on the DMS for Lancy. Worth it?
   *Not now:* the push stays as it is, file and all; Lancy fetches only
   originals it no longer holds.
4. **Cache size and retention.** How large may the working set be on the
   Threadripper, and should it be emptied by the retention rules?
   *Decided:* its own limits (180 days unused, 20 GB by default), not the
   retention rules; the administration shows it and can empty it.
5. **Versions the DMS deletes.** Superseded versions may be purged in the
   DMS while Lancy still holds their index. Keep their stored file (a mix of
   both modes), or accept that their original is gone?
6. **Audit.** The DMS now sees a service account's download per view. Is
   Lancy's own log of who opened which document enough, or must each view
   reach the DMS's audit trail?
