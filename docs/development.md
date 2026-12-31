# Developing Lancy

Running Lancy from source, the API by area, the checks and releases. Installing it: [deployment/](deployment/README.md).

## Running it

The eval tools run in their own environment:
`uv venv .venv && uv pip install -r eval/requirements.txt`. Both this and
the backend environment use Python 3.13 (`.python-version`), which uv
installs if the system lacks it, independent of the system Python.

The backend runs locally against the development services
([deploy/dev/](../deploy/dev/)) on a GPU machine:

```
cd backend && uv sync --extra cpu      # dev machine without NVIDIA GPU; images use --extra cuda
.venv/bin/python -m lancy.ingest --corpus-root ../eval/corpus --subset dms --kb dms2 --reset
.venv/bin/uvicorn lancy.api:app --port 8090 --reload
```

`POST /api/v1/answer` answers a question from a KB (`{"question": …, "kb": …}`):
claims, each cited by source handle and verbatim quote, a status (answered,
partial, insufficient evidence) and the passages shown to the LLM (Qwen4-35B-A3B,
`LLM_BASE_URL`). With `"include_superseded": true` superseded and
invalid versions of pushed documents are searched too, marked as such in the
prompt and on every citation. With `"agent": true` the LLM may search again
for parts of the question the first passages do not cover (up to
`AGENT_SEARCHES` more searches); the response lists every search (`steps`)
and the LLM's check of the question's parts (`parts`). The loop ends after
`AGENT_TIMEOUT_S` (90 s) at the latest, and the answer is written from the
passages found so far; `agent.exit_reason` says why it ended (`done`,
`max_agent_steps`, `repeated_search`, `user`, `timeout`). `"thinking"` sets the
answer's thinking level, one of `LLM_THINKING_LEVELS` (422 for any other;
none offered for a model without levels), in place of `LLM_REASONING_EFFORT`;
`/api/v1/auth/me` lists the levels and the default (`thinking_levels`,
`thinking_default`), and the record keeps the level chosen. With `"open":
true` (after an answered turn; 422 otherwise) a follow-up is answered freely
in Markdown from the previous turn's passages, or a document scope read in
full, without a search: `form` "open", the text in `markdown` citing sources
by handle (handles it was not given are removed and counted in
`removed_handles`), no claims, its own prompt version
([ADR 0002](adr/0002-open-follow-ups.md)).

Conversations (`/api/v1/conversations`) belong to the user who started them
and keep one KB. `POST /api/v1/conversations/{id}/answer` asks the next
question: the first is answered as above; a follow-up sees the last three
turns (questions and claims) and starts from the previous turn's passages,
and the agent loop decides whether they suffice or searches for what they
lack. Rename (`PATCH`) and delete (`DELETE`, which hides the conversation;
its answer records stay). `POST /api/v1/answer` stays outside conversations.
A conversation created with `"documents": [doc, …]` (at most 10 of its KB,
not with `filters`) is scoped to them: each turn reads them whole when the
answer's prompt stays within `DOCUMENT_READ_TOKENS` (counted with vLLM's
`/tokenize`; the answer then has `DOCUMENT_ANSWER_MAX_TOKENS`), else searches
them alone; the answer's `reading` says which (`full` or `passages`), and a
step `by` "documents" lists the chunks read. `POST /api/v1/kbs/{kb}/scope`
estimates a scope's size before the first question, from the chunks' stored
token counts with a margin ([ADR 0001](adr/0001-ask-about-documents.md)).
`POST /api/v1/conversations/{id}/answer/stream` answers the same way as
server-sent events: each search as it starts and returns, the agent's
turns (`agent`: the turn, the tokens so far, the searches taken and allowed),
the passages, the model's phase (`phase`: thinking, with its tokens so far, every 1.5 s, then
writing), each claim as it is written (or, for an open follow-up, its
Markdown piece by piece as `text`), then the whole answer; its
`timings_ms` keep the model reading the prompt (`prompt`) and thinking
(`thinking`) within `generate`. Each claim carries a `layout`
(`sentence`, `paragraph`, `bullet`, `step`), and its text may hold `**bold**`.
`POST …/answer/now` ends the agent's search in a streamed answer (the chat's
"Answer now"), `POST …/answer/stop` the answer itself.
Pushed documents (the DMS intake, `PUT /api/v1/kbs/{kb}/documents/{doc_id}/revisions/{revision}/versions/{version}`)
are indexed by the ingest worker; a push carries PDF, DOCX, XLSX, PPTX, ODT,
ODS, ODP, EML, MD or TXT, any other file type is refused (415). The API is the only process on the app
database (`data/lancy.db`; Turso locks the file per process), so the worker
claims its jobs through the API's internal endpoints, with a shared token:

```
WORKER_TOKEN=… .venv/bin/uvicorn lancy.api:app --port 8090
WORKER_TOKEN=… API_URL=http://localhost:8090 .venv/bin/python -m lancy.worker
```

The worker reads pushed files from the intake folder (`INTAKE_DIR`), so it runs
on the API's host or shares that folder. It waits out API restarts; as it
starts, a job its previous run left running is marked failed ("interrupted"),
so the version can be pushed again. Pushed files are kept, so a KB's versions
can be indexed again without the DMS (`POST /api/v1/kbs/{kb}/reindex`, or
Admin › Documents): those indexed with an earlier parser, chunker or embedder
(stale) and the failed ones, or all; each keeps its passages until its job
replaces them.
[examples/push_document.py](../examples/push_document.py) pushes one file with
its metadata and waits until it is indexed: a starting point for a DMS
connector (`uv run examples/push_document.py --help`). The intake API, what
it does with versions and how a sync job uses it:
[docs/intake-api.md](intake-api.md).

Metadata filters: an admin chooses per KB which metadata fields it offers as
filters (`PUT /api/v1/admin/kbs/{kb}/filters`; candidates with their document
counts at `GET …/fields`) and which of them a push must carry (a push
without one is refused with 422). One date field can carry `last_years`: new
chats and searches in the UI then start with that period, from today back
(`default_filters` of each KB in `GET /api/v1/kbs` and `/auth/me`); users can
change or clear it, documents without the date are outside it, and requests
to the API are not filtered by it. `GET /api/v1/kbs/{kb}/filters` lists each
filter with its values and document counts (years for a date). A filter
(`{"document_type": ["SOP"], "document_released_at": {"years": [2025, 2026]}}`)
is taken by `/answer`, `/retrieve` and a new conversation (fixed for its
turns), and as a JSON query parameter `filters` by the chunk and document
lists. `POST /api/v1/kbs/{kb}/documents/match` matches pasted lines (DMS
numbers, paths, file names) to documents. Every document gets its language
detected at ingest (`detected_language`). A corpus KB gets its metadata from
a corpus manifest, at ingest (`--manifest`) or onto indexed chunks without
parsing again:

```
.venv/bin/python -m lancy.metadata --kb dms2 --manifest ../eval/corpus/dms.manifest.yaml
```

Every endpoint needs a login, except the worker's and `/healthz`. Users log in one of two
ways (`LOGIN_METHOD`, or the login settings in the administration): with
their directory account over LDAPS (`LDAP_URL`, `LDAP_BIND_TEMPLATE`,
`LDAP_BASE_DN`; see `lancy/config.py`) at `POST /api/v1/auth/login`, or at an
OpenID Connect provider such as Keycloak or Entra ID (`OIDC_ISSUER`,
`OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_ADMIN_GROUP`, `OIDC_CA_FILE`,
`PUBLIC_URL`; the redirect URI is
`{PUBLIC_URL}/api/v1/auth/oidc/callback`). A CA file (`LDAP_CA_FILE`,
`OIDC_CA_FILE`) that does not exist stops the API at start; it is read once.
Either way a session cookie is set;
the password login also returns the token for a Bearer header. A KB is read
by the members of its groups; admins (`ADMIN_GROUP`) register KBs and set
their groups under `/api/v1/admin/`, issue API tokens, and manage local
accounts. Scripts and systems use API tokens (`/api/v1/admin/tokens`): each
reaches all KBs (present and future) or those listed, and only the endpoint
scopes it holds: `documents:write` (push, set invalid or valid, delete,
cancel), `documents:read` (documents, indexed documents, jobs, related),
`search` (`POST /retrieve`), `answer` (`POST /answer`), `stats`
(`GET /kbs/{kb}/stats`), `chunks:read` (`GET /kbs/{kb}/chunks`); `batch` and
`openai` are planned. A KB outside a token's KBs answers 404, an endpoint
outside its scopes 403. Local accounts exist for development and
the eval (`LOCAL_LOGIN=true`); the first admin is created with the API
stopped:

```
LOCAL_LOGIN=true .venv/bin/python -m lancy.auth add-user admin --admin
```

The eval scripts send `LANCY_TOKEN` as their Bearer token.
[deploy/dev/ldap-test/](../deploy/dev/ldap-test/) runs a test directory
(lldap over LDAPS) with users in two KB groups and the admin group;
[deploy/dev/idp-test/](../deploy/dev/idp-test/) a test OpenID Connect
provider (Keycloak) with the same users and groups.

## Frontend

The frontend (Next.js) runs locally too and forwards `/api` to the backend:

```
cd frontend && npm ci
BACKEND_URL=http://localhost:8090 npm run dev   # http://localhost:3000
```

It has the login page (a session that ends while a page is open leads back
to it, with a message), the chat (the user's conversations by period in the
sidebar, with a filter, rename and delete; each at `/c/{id}`; KB picker and
the KB's metadata filters, both fixed once the chat has a question, the
agent and superseded options, answers streamed and set as paragraphs and
lists with citation chips (the handle, `S1`, or the file name, as chosen in the
user menu; name, page and passage on hover), the documents panel with passages rendered as
Markdown and the cited quotes highlighted, the agent's searches and its check
of the question's parts), the Explorer at `/explore` (the retrieval probe and
the chunk browser: a document found by part of its file name, its chunks
with their sizes; both under the KB's filters; and the KB's statistics:
chunk sizes and chunks per document; on the KBs the user reads),
batch analysis at `/batch` and, for admins, the
administration at `/admin`: knowledge bases (title, the groups that read
each, its reranker instruction, its filters), documents per KB (pushed
versions with their state and error, documents loaded by the corpus ingest,
both under the KB's filters; upload by hand through the intake with the
KB's filter fields, set invalid or valid, delete one or all a filter leaves;
re-index, with what each version is indexed from), the intake queue
(the jobs queued, running and finished in the last day as a flow, with the
running one's step and pages; whether the ingest worker is running; stop and
start the ingest; the queued ones in the worker's order, the last day's outcomes with median
run and wait times and an estimate of the time left, the jobs finished
lately with their errors; cancel a queued or running job), accounts, API tokens
(scopes, shown once when created), statistics (answers, speed, logins,
ingestion, database and index, the server's version and uptime), general settings (how many candidates the
reranker scores, passages an answer is written from, searches the agent may
add), the event log (above it the job being indexed) with the LLM-debug switch,
data retention (how long chats with their answer records, LLM exchanges,
log entries and batch analyses are kept; off by default) and the login settings (`/setup` leads there).

## More of the API

`GET /api/v1/answers/{id}` returns the record of an answer: to its user while
they may still read its KB, and to admins. Batch jobs, likewise, only while
their KB is readable.
The citation viewer (`/view/{answer id}?doc=…&cite=…`, opened from the
documents panel) shows a cited PDF with each passage's boxes and the quoted
words marked; it reads `GET /api/v1/answers/{id}/view`,
`GET /api/v1/kbs/{kb}/positions?doc=…` (where each chunk sits) and
`GET /api/v1/kbs/{kb}/file?doc=…` (the original; `&download=true` to save
it; anything but a PDF is always a sandboxed download, as originals are
served on the app's own origin). Other formats, and PDFs on request, are shown as Docling parsed them
(`GET /api/v1/kbs/{kb}/parsed?doc=…`, read from the parse cache, never parsed
by the API). Pushed originals come from the intake folder, corpus ones from
`CORPUS_ROOT` (the ingest's `--corpus-root`; several corpora separated by `:`),
on the machine the API runs on: an ingest elsewhere brings no files here. Chunks indexed before page
boxes and item references were stored get them with
`python -m lancy.boxes --kb <kb>`, from the parse cache.
`GET /healthz` answers `{"status": "ok"}` without a login, for container
healthchecks and proxies (liveness only).
`GET /api/v1/admin/jobs` is the intake queue behind the admin's Queue page:
whether the ingest is stopped (by whom, when), the worker's last call to the
API's internal endpoints (kept in the API process, so none until the worker's
first call after an API start; the worker polls every 2 s while idle and
reports every 5 s while it prepares a document), the running jobs with the
pages read, the next `limit`
queued in the worker's order, the last 24 hours' outcomes with median run
and wait times, and the last `limit` finished jobs (`finished=done|failed|cancelled`
for one state); each job with its version's file name and title.
`POST /api/v1/admin/kbs/{kb}/documents/delete` deletes the documents named in
`docs` at once, pushed or loaded by the corpus ingest; `GET
/api/v1/admin/kbs/{kb}/reindex` says what a re-index would work from (cached
parse, file, document source, or nothing).
`PUT /api/v1/admin/ingest` with `{"stopped": true}` stops the ingest across
all KBs, `false` starts it again; it holds through restarts. The running job
goes back to its place in the queue, unless its chunks are being written.
A stop, a cancel or the time limit (`INGEST_JOB_TIMEOUT_S`) ends a job while
its document is parsed or embedded: the worker then replaces its own process,
since Python cannot end the thread a parser or model call runs in, and loads
the models again.
`GET /api/v1/admin/events` is the event log: every login attempt and every
pushed version's outcome (indexed, failed, cancelled, invalid, valid,
deleted) and every retention run, filtered by `kind`, `outcome`, `kb` and
`days`. `GET`/`PUT /api/v1/admin/retention` read and set the retention
policy, `POST …/retention/due` previews a policy, `POST …/retention/apply`
applies the saved one at once. `GET /api/v1/admin/llm` is the LLM in use
(endpoint, model, thinking settings) beside the deployment's;
`POST …/llm/check` tries settings unsaved (endpoint, model with its context
length, a tool call, JSON-schema output), `PUT` saves them after the same
check and switches the API's LLM client at once, `DELETE` returns to the
deployment's (`lancy.llm_settings`; the key stays `LLM_API_KEY`). Failed logins are
limited per user name and per address (`LOGIN_MAX_FAILURES`,
`LOGIN_MAX_FAILURES_PER_ADDRESS`, `LOGIN_WINDOW_MINUTES`); behind the
frontend, the client's address comes from `X-Forwarded-For`, which the TLS
proxy in front must set and the backend trusts from `FORWARDED_ALLOW_IPS`.
Batch analysis (`/batch`): the same typed questions put to many documents of
a KB, each read in full, as a job on the server; each answer comes with the
quote that supports it. `POST /api/v1/kbs/{kb}/analyze` processes one full
document; `/api/v1/batch/jobs` and `/api/v1/batch/question-sets` hold jobs
and saved questions (token scope `batch`). A document longer than the
model's context is read in parts (at most `ANALYSIS_MAX_PARTS`, 8). In direct
mode a job carries one instruction instead (`"instruction"` in place of
`"questions"`, such as "rewrite this regulation for the new tool"): each
whole document gets the model's reply as Markdown, shown per document with a
copy button and downloaded as a zip of Markdown files (`export?format=zip`).
A document is never read in parts here: one whose reply would not fit next to
it in the context is skipped as too long.
`POST /api/v1/searches` runs a document search and saves it with its result
(the `/search` inquiry; the same query, KB and options again update the
saved one); `GET /api/v1/searches` lists the user's saved searches,
the result also has `objects`, the master data objects the query names and
those the five best documents are about; `GET /api/v1/searches/{id}` returns one with its result as found, `POST
…/{id}/run` searches again, `PATCH` renames it or sets its checked
documents, `DELETE` hides it. `POST /api/v1/search/documents` is the
document search unsaved (API tokens, `eval/run_next.py --documents`): the reranked pool grouped into
documents, each with its metadata and its passages as the probe returns them,
and the documents the query names; `GET /api/v1/kbs/{kb}/passages?ids=…`
returns passages by chunk ID for the viewer opened from a search
(`/view/search`).
`POST /api/v1/retrieve` is the Retrieval Probe (also used by `eval/run_next.py`):
each passage names the sub-queries that found it (`found_by`) and its rank and
score before reranking (`fused_rank`, `fused_score`); with `explain` it returns
the reranker's whole pool, each passage also with its score per sub-query
(`sub_scores`) and the words the keyword search matched (`matched_terms`);
`GET /api/v1/kbs/{kb}/stats` gives chunk counts and the token distribution of a
KB.

## Ingest on the GPU machine

A large corpus is ingested on the GPU machine by the development services'
`ingest` service, which builds the backend image from `BACKEND_DIR` and reads
the corpus from `CORPUS_DIR` (both in `deploy/dev/.env`):

```
cd deploy/dev
docker compose run --rm --build ingest --corpus-root /corpus --subset . --kb <kb> --reset
```

PDFs are read with pypdfium2, and their table cells by PaddleOCR-VL
(`vllm-ocr` in the development services) instead of TableFormer, so every ingest needs that
instance; `TABLE_VLM=false` falls back to TableFormer.

## Checks

CI (`.github/workflows/ci.yml`) runs on every push to `main` and every pull
request: `ruff check` and the offline tests for the backend, the typecheck,
unit tests (vitest, `src/lib/*.test.ts`) and production build for the
frontend. Locally:

```
cd backend && .venv/bin/ruff check src tests && .venv/bin/python -m pytest -q
cd frontend && npm run lint && npm run typecheck && npm test && npm run build
```

The frontend's API types come from the backend's OpenAPI schema. After
changing a route or a response model:

```
cd backend && .venv/bin/python -m lancy.openapi > ../frontend/openapi.json
cd frontend && npm run api-types
```

CI fails when either file is out of date. Routes that return a plain `dict`
are still typed by hand in `frontend/src/lib/api.ts`.

The service tests need OpenSearch (and some vLLM) from the development services:
`pytest --service`. CI skips them.

## Releases

Versions come from the commit messages, in Conventional Commits:
`<type>(<scope>): <description>`, types `feat`, `fix`, `refactor`, `docs`,
`chore`; scopes `backend`, `frontend`, `retrieval`, `ingest`, `eval`,
`config`, `docs`, `deploy`. On every push to `main`, release-please
(`.github/workflows/release-please.yml`, `release-please-config.json`) keeps
one release PR open: a `fix` since the last release makes a patch, a `feat` a
minor version (before 1.0.0, a breaking change too), and the `feat`, `fix` and
`perf` messages go into `CHANGELOG.md`. Merging the PR writes the version into
`version.txt`, `backend/pyproject.toml`, `backend/uv.lock` and the frontend's
package files, tags it (`v0.8.0`) and publishes the GitHub release.

The release workflow then publishes the images
(`.github/workflows/release.yml`, called from release-please's; a `v*` tag
pushed by hand starts it too): `ghcr.io/rlei-odes/lancy-backend` and
`lancy-frontend`, `linux/amd64` and `linux/arm64`, tagged `0.8.0`, `0.8` and
`latest` (a pre-release only under its own tag), with SBOM and provenance,
signed keyless with cosign. It first checks that the tag matches
`backend/pyproject.toml`'s version. While the release PR is open, a job sets
`LANCY_VERSION` in `deploy/app/.env.example` and `compose.yaml` to the minor
version it releases, so new installations start on it. The release PR also
sets the release tag the install guides fetch their files from (the lines
marked `x-release-please-version` in `docs/deployment/app-host.md` and
`llm-host.md`).

## Contents

| Path | What |
|---|---|
| [docs/feature-inventory.md](feature-inventory.md) | Every capability: carried over, reworked, new or dropped, with phase |
| [docs/eval-plan.md](eval-plan.md) | Golden set format, metrics, corpora, comparison with Lancy 0.x |
| [docs/build-vs-use.md](build-vs-use.md) | What each component provides, what Lancy builds, deployment |
| [BACKLOG.md](../BACKLOG.md) | Next steps, open decisions, items to verify |
| [SECURITY.md](../SECURITY.md) | Supported versions, how to report a vulnerability, how dependencies are kept safe |
| `.github/workflows/ci.yml` | CI: backend lint and offline tests, frontend typecheck, unit tests and build |
| `.github/workflows/release-please.yml`, `release.yml` | Releases: the release PR, the tag, the images on GHCR |
| [tools/screenshots/](../tools/screenshots/README.md) | Screenshots for the website and presentations, from a demo instance on the synthetic corpora; the feature list they illustrate |
| `.github/dependabot.yml` | Dependabot security updates for the backend (uv) and frontend (npm) dependencies |
| `backend/` | Backend (Python, Haystack). In `src/lancy/`: `api.py` (the app and its lifespan), `routes/` (the HTTP routes by area: auth, search, viewer, chat, batch, intake, admin, directory), `deps.py` (who calls, and which KBs they reach), `answering.py` (the answer pipeline), and one module per capability (ingest, intake, search, answer, agent, analysis, batch, …) |
| `frontend/` | Frontend (Next.js, Tailwind): login, chat, documents panel, setup |
| `deploy/dev/` | Docker Compose for the development services on a GPU machine (OpenSearch, vLLM embedder, reranker and table reader, Langfuse); `.env.example` documents the memory settings |
| `deploy/llm/`, `deploy/app/` | Docker Compose for production: the LLM host (the LLM, kept on its newest build by `update-llm.sh`; optionally the reranker and table reader) and the app host (Caddy, frontend, API, worker, OpenSearch, the retrieval models); guide in `docs/deployment/` |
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
| `examples/push_document.py` | Pushes one document version with its metadata through the intake API and waits until it is indexed |
| `eval/run_batch.py`, `eval/score_batch.py` | Record batch analysis runs for `golden/batch.yaml` and score them (`--check corpus` verifies the labels' quotes) |
| `eval/push_dms.py` | Pushes the DMS corpus through the intake with DMS numbers and revisions from the manifest |
| `eval/check_access.py` | Restricted golden questions: asked by an account without access to the KB, every question must return nothing |
| `eval/runs/` | Recorded runs |

Private documents and their golden sets never enter this folder; see the eval
plan.
