# ADR 0004: Git and BookStack sync

Status: proposed (20.12.2026).

## Context

Lancy takes documents by push only: a DMS, or a job beside it, sends each
version with its metadata through the intake API, and Lancy never reads from
the DMS ([intake-api.md](../intake-api.md); the DMS intake row of
[feature-inventory.md](../feature-inventory.md) says Lancy builds no DMS
connector). That suits a DMS, which has an integration of its own and
metadata only it can map.

Two sources call for the opposite direction:

- **Git repositories** on an internal Forgejo (and, for trying the feature,
  GitHub): READMEs, runbooks and docs, and for some repositories the code
  itself, so Lancy can answer "where is X configured" or "how does Y work".
- **BookStack**, the IT team's wiki: how-tos and runbooks, often with
  screenshots.

Neither has anyone to write a pusher for it, both have a standard API, and
what Lancy would need to know is the same for every instance: where it is,
a credential, which repositories or books, and which KB they feed. That is
configuration an admin can give in the administration, not an integration
project.

What the existing pieces already give a sync:

| Piece | What it gives |
|---|---|
| `intake.push` | Stores a version, skips the same file (SHA-256), updates metadata without indexing again, queues an ingest job; `delete_previous` keeps only the newest version |
| `intake.list_versions` | What a KB holds, with each version's `source_ref` and metadata, so a sync compares without downloading |
| `intake.delete` | Removes a document and its chunks |
| Ingest worker, queue page | Indexes the pushed versions; jobs, progress and failures shown in Administration → Queue |
| API background loops | `retention.loop`, `batch.loop`, `originals.loop` run in the API process, the one process on the app database |
| `lancy.originals` | Named external sources in a mounted YAML file, secrets from environment variables, TLS with an own CA, `allow_http` |
| Docling | Reads Markdown and text; a source file wrapped in a Markdown code fence becomes a `CodeItem` with its language (checked below) |

## Decision

### A sync pushes through the intake, from inside the API

A **sync** is a job Lancy runs itself: it reads a source, compares it with
what the KB holds, and calls the same `intake.push` and `intake.delete` a
DMS's pusher reaches over HTTP. Everything downstream (storage, jobs,
indexing, the queue page, the viewer, retention) is unchanged and does not
know a document came from a sync.

The sync runs as one more loop in the API process (`sync.loop`, beside the
retention and batch loops), since the API is the only process on the app
database and the sync reads its configuration and the KB's versions from
there. One run at a time. Git runs as an `asyncio` subprocess and BookStack
over `httpx`; the blocking intake calls go through `asyncio.to_thread`, so
the event loop is never blocked. A run is stateless with respect to the
source: it lists the source, lists the KB, and pushes or deletes the
difference. A run stopped by a restart is simply run again.

### Why a sync is built into Lancy

The DMS intake keeps its rule: Lancy does not read from a DMS. A DMS needs
an integration that knows its classes, statuses and release rules, and that
knowledge belongs to the people who run it. Git hosts and BookStack differ
in what matters here:

- **The mapping is fixed.** A file in a repository or a wiki page maps to a
  document the same way on every instance (the tables below). There is
  nothing a deployment would map differently, so nothing an outside flow
  would add.
- **The admin configures it in Lancy.** Choosing a repository or book from a
  list, the KB it feeds, and seeing each run's result belong on one page in
  the administration. A flow outside Lancy would need its own configuration
  page, scheduler, run records, deployment and API token, and could still
  not show any of it in Lancy's administration.
- **The pieces are there.** The intake, the queue, background loops in the
  API and the request handling of `lancy.originals` (TLS, own CA, plain
  HTTP refused by default) cover most of it; what is new is reading two
  APIs and Git.

The intake API stays open, so a source that needs its own mapping (a DMS,
or a Git host with conventions of its own) is still served by a flow
outside Lancy.

### Connections and syncs in the administration

Administration → Sync holds both.

A **connection** is a source instance with its credential (`+ Connection`):
a kind (Forgejo, which also serves Gitea; GitHub; BookStack), a title, the
base URL, the token (BookStack: token ID and secret; GitHub without a token
reads public repositories only), and for an internal host its CA
certificate (PEM, pasted) and whether plain HTTP is allowed. `Test` reads
the list of repositories or books with it before it is saved. TLS checks,
plain HTTP refused unless allowed, timeouts and error messages without a
credential follow `lancy.originals` and share its code.

**Tokens are stored encrypted** in the app database: Fernet (AES with an
HMAC) from `cryptography`, a new dependency, pinned, as the standard
library has no authenticated encryption. The key comes from the environment
(`SECRETS_KEY`); without it, connections with a token cannot be saved, and
the page says so. A token is written, never read back: the API returns
only whether one is set, the page offers to replace it, and no log or error
message holds it. A new key makes the stored tokens unreadable; they are
then entered again. These are the first secrets Lancy keeps outside the
environment, and they give read access to repositories and the wiki: the
deployment gives each connection a read-only token of a user that reads only
what the KBs are meant to hold.

A **sync** (`+ Sync`) takes a connection, the repositories or books it reads
(listed from the connection, several per sync), the KB it feeds, the
content (below for Git), and the schedule. A KB can have several syncs, and
a repository can feed several KBs through separate syncs. Stored in the app
database (`sync_connection`, `sync`, `sync_item`), changed through
`/api/v1/admin/syncs`. Only admins see and change connections and syncs.

The page's hint states what readers get: everything a sync reads is shown to
every reader of the KB, by the KB's groups in Lancy, not by the
permissions in the source.

### Schedule

Each sync runs every *n* hours (default 24) or only when started (`Sync
now`). The loop checks once a minute for a sync that is due; a sync missed
while the API was down runs when it is back. Each run is recorded
(`sync_run`: start, end, state, documents pushed, unchanged, metadata only,
deleted, skipped with reasons, the error) and shown with the sync; an event
of kind `sync` goes to the log. The ingest jobs a run queues come after the
DMS's pushes in the queue (`claim_job` orders pushes, then sync jobs, then
re-indexing), so a first sync of a large repository never holds up the DMS.

### Deleting is only from a complete listing

A run deletes a KB's document only when its source listed completely and
without error and the document was not in it. A repository that answers
404, a token that expired, a BookStack page list cut off by an error: the run
fails and deletes nothing. Removing a repository or book from a sync, or
deleting the sync, deletes its documents after a confirmation. A sync
touches only documents under its own ID prefix (below), so documents pushed
by a DMS or by another sync into the same KB are never compared or deleted.

### Only the current state

Every push sets `delete_previous`: once a changed file is indexed, its
earlier version is deleted. The KB holds the repository's branch and the
wiki as they are now; the old version stays searchable until the new one is
indexed.

### Git

**Reading.** HTTPS only. Each repository is kept as a shallow bare clone of
one branch (`SYNC_DIR/<sync>/<repository>.git`, `--depth 1 --single-branch`,
the default branch unless the sync names one), fetched at each run.
`git ls-tree -r -l HEAD` lists every file with its mode, blob ID and size,
so the selection below needs no file contents; `git cat-file --batch` reads
the selected blobs. The `git` binary is added to the backend image (Debian's
package): one code path for Forgejo, GitHub and any other host, without a
Python Git library. The token reaches Git as an `http.extraHeader` through
`GIT_CONFIG_COUNT`/`GIT_CONFIG_KEY_0`/`GIT_CONFIG_VALUE_0` in the
subprocess's environment, so it is neither in the command line nor in the
clone's config; `GIT_TERMINAL_PROMPT=0`; `GIT_SSL_CAINFO` from `ca_bundle`.

**Listing repositories** for the administration is the only part that
differs per host: Forgejo and Gitea `GET /api/v1/user/repos`, GitHub
`GET /user/repos` (or `/users/{owner}/repos` without a token). Each gives
the clone URL, the default branch and the web URL.

**Content**, per sync:

| Content | Files |
|---|---|
| Text | `.md` and `.txt` |
| Everything | Text, source code and configuration (`parsing.CODE_SUFFIXES`, by extension and a few names such as `Dockerfile` and `Makefile`), and the document formats Lancy reads (PDF, Office, OpenDocument) |

In both, per sync, include and exclude globs (`docs/**`, `!**/fixtures/**`).
Always left out, and counted as skipped with the reason: symlinks and
submodules, Git LFS pointers, files over `SYNC_MAX_FILE_KB` (default 512 for
text and code; the intake's limit for documents), files with a NUL byte or
not valid UTF-8 (text and code), lock files, minified and vendored files
(`*.lock`, `package-lock.json`, `*.min.js`, `vendor/`, `node_modules/`), and
files that commonly hold secrets (`.env*`, `*.pem`, `*.key`, `id_*`,
`*.p12`, `credentials*`). The last matters most: every reader of the KB sees
every passage, so a key committed to a repository would become an answer.
The admin sees the counts per repository before saving a sync (`Preview`:
a run without pushing).

**Code is parsed as code.** The code suffixes join `parsing.SUFFIXES`, so
they are also accepted by the intake API. The file is stored as it is (the
viewer and the hash see the real file); the parser wraps it in a Markdown
code fence with its language, longer than any run of backticks in the file,
and gives it to Docling's Markdown reader. Checked on
`backend/src/lancy/worker.py` (178 lines, chunks of 512 tokens): one
`CodeItem` with the language Python, cut by HybridChunker at blank lines
into 6 chunks that mostly follow function boundaries; only the first chunk
keeps the fence line. No code-aware chunker for now; whether one is needed
is decided by the measurement below.

**Identity and metadata** of a file:

| Field | Value |
|---|---|
| `doc_id` | `git:<connection>:<owner>/<repository>:<path>` with `%` and `/` percent-encoded, one path segment as the intake requires; a rename is a new document |
| `revision`, `version` | `1`, and the commit time of the synced HEAD with its short ID (`20261220T101500-ab12cd3`), which orders naturally |
| `source_ref` | The blob ID: a run pushes a file only when its blob ID differs from the one the KB holds |
| `title` | The path (`docs/development.md`): it is embedded with every passage and read by keyword search |
| `document_class`, `document_type` | The repository; `Markdown`, `Text`, or the code's language |
| `external_url` | The file at the indexed commit: Forgejo `{web}/src/commit/{sha}/{path}`, GitHub `{web}/blob/{sha}/{path}` |
| `extra` | `repository`, `branch`, `commit`, `path`, `sync` |

### BookStack

**Reading** through BookStack's REST API with an API token
(`Authorization: Token <id>:<secret>`). A sync selects books, or shelves,
which are expanded to their books at each run, so a book added to the shelf
follows. Each run lists the pages of those books (`GET /api/pages`, filtered
by book, paged), leaving out drafts and templates, and compares each page's
`revision_count` with the version the KB holds. Only a changed page is read:
`GET /api/pages/{id}` for its tags and names, and
`GET /api/pages/{id}/export/markdown` for its content, pushed as a `.md`
file. Book and chapter names are read once per run. Requests are paced
below BookStack's default limit (180 a minute): a first sync of 1,000 pages
takes about 12 minutes, later runs read only what changed.

Markdown, because Lancy reads it already and HTML stays out (originals are
served on the app's own origin). A page written in the WYSIWYG editor is
converted by BookStack's export.

*Verify* on the IT team's instance before building on it: that the page list
carries `revision_count`, that a saved change of tags raises it, and how the
Markdown export renders WYSIWYG tables and callouts (if as raw HTML, Docling
reads them as text; `export/plaintext` is the fallback).

**Identity and metadata** of a page:

| Field | Value |
|---|---|
| `doc_id` | `bookstack:<connection>:<page id>`: stable when a page is renamed or moved within the synced books |
| `revision`, `version` | `1`, and the page's `revision_count` |
| `title` | `Book › Chapter › Page`: a page's own name (`Installation`) is often ambiguous without its book |
| `document_class`, `document_type` | The book; `Wiki page` |
| `author`, `document_created_at`, `document_released_at` | Last editor, creation and update date |
| `external_url` | `{url}/link/{page id}`, BookStack's permanent link |
| `extra` | `book`, `chapter`, `tags` (BookStack's tags as `{name: value}`, offered as filters like any `extra` key), `sync` |

A change of book or chapter name changes the title of its pages, which
indexes them again (the title is embedded). Metadata is compared with the
KB's record at every run, so such a change is found without reading the
pages' content.

**Attachments.** A page's file attachments are synced as documents of
their own when Lancy reads their format (`parsing.SUFFIXES`: PDF, Office,
OpenDocument, EML, MD, TXT, and code in a sync with Everything); others are
counted as skipped, and link attachments are left out. Each run lists the
attachments of the synced pages (`GET /api/attachments`, filtered by page)
and reads only a changed one (`GET /api/attachments/{id}`, its content in
base64).

| Field | Value |
|---|---|
| `doc_id` | `bookstack:<connection>:attachment:<id>` |
| `revision`, `version` | `1`, and its `updated_at` as `20261220T101500`, which orders naturally |
| `title` | `Book › Chapter › Page › attachment name` |
| `document_class`, `document_type` | The book; `Wiki attachment` |
| `external_url` | `{url}/attachments/{id}` |
| `related` | The page's `doc_id`, so the page and its files are linked both ways |
| `extra` | `book`, `chapter`, `page`, `sync` |

An attachment removed from its page, or whose page is gone, is deleted like
a page.

**Access.** Lancy does not mirror BookStack's permissions. The sync reads
what the token's BookStack user may read, and every reader of the KB reads
all of it (the page's hint says so). The deployment gives the token a
BookStack user with a role that reads exactly the shelves meant for the KB,
and gives the KB the groups of that audience. Content with narrower
permissions goes into another KB, with its own sync and token, or stays
out.

**Images** stay in the exported Markdown as links to BookStack. Screenshots
are not read in this step; see open question 1.

### Measured before it ships

The new formats change no existing parse: PDF, Office, EML, MD and TXT go
through the same path. The DMS and SDS golden sets are run once to confirm
unchanged scores.

For the new sources, a golden set `eval/golden/it.yaml` over a corpus
`eval/corpus/it/`: a pinned snapshot of this repository (its docs and code)
and a synthetic IT wiki in BookStack's Markdown export, with question types
*how-to* (wiki), *where in code* ("where is the parse cache key computed"),
*configuration* ("which variable limits the originals cache"), and *across*
(doc and code). Scored per type at k 1, 5, 10. That set is the baseline for
the retrieval changes code may need, each measured before it is adopted: an
analyzer that splits identifiers (`snake_case`, `camelCase`; OpenSearch's
`word_delimiter_graph`), code-aware chunking, a KB reranker instruction for
code (the existing per-KB setting).

## Consequences

- Repositories and the wiki become KBs an admin configures in a few clicks;
  no pusher to write or run.
- Lancy reads from external systems on its own schedule; Git and
  `cryptography` become part of the backend image.
- Lancy holds read tokens for repositories and the wiki in its database,
  encrypted with a key from the environment. Anyone with both the database
  and the key can read them; an admin can point a connection at any URL the
  API host reaches.
- The KB is a copy of the source as of its last run: a change shows up after
  the next run and its indexing.
- BookStack's per-page permissions are not carried over: one KB per
  audience.
- Code joins the formats the intake accepts.
- Answers about code cite passages of files at a commit, with a link to that
  commit's file.

## Order of work

1. Git sync, Text content, GitHub and the administration page; tried locally
   on public and private GitHub repositories.
2. Everything content: code parsing, the skip rules, the IT golden set and
   its baseline.
3. BookStack sync, pages and attachments.
4. The internal Forgejo (its CA, a read-only token).
5. Images: a decision of their own (open question 1).

## Open questions

1. **Screenshots.** BookStack pages hold screenshots that often carry the
   answer (a dialog, a setting). Reading them needs the image captioning of
   the feature inventory (P1): fetch each image through the connection
   (BookStack's `local_secure` storage needs the token), describe it with the
   VLM, and put the description into the page's text where the image stands.
   Docling's picture description through an OpenAI-compatible endpoint is
   the component to try (*verify*). Worth its own ADR once text works.
2. **History.** Only the current state is kept. Is "what did this page say
   last month" a question the IT team asks?
3. **Branches.** One branch per repository. Are release branches or tags
   wanted as separate KBs?
