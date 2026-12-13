# CLAUDE.md — Agent Instructions

## Project

Lancy (1.0 line) is a RAG system for regulated manufacturing documents (8D
reports, specifications, SOPs) pushed in from a DMS. The goal is retrieval and
citation quality. Stack: Haystack 3 (orchestration), OpenSearch (search),
Docling (parsing), vLLM (all models, OpenAI-compatible), Turso (app data,
embedded), Next.js frontend. The earlier code base, Lancy 0.x, lives in
`../lancy`; borrow ideas and code from it, not its architecture.

Read before changing anything substantial:

| Doc | What it settles |
|---|---|
| `docs/feature-inventory.md` | Every feature with its phase (P0/P1/P2), target environment, GPU budget |
| `docs/build-vs-use.md` | What each component provides, what Lancy builds itself, deployment |
| `docs/eval-plan.md` | Golden sets, label format, metrics, corpora, baselines |
| `BACKLOG.md` | Next steps, open decisions, items to verify; tick items off as they are done |

## Use components before building

The components are chosen for what they already do. Before writing code for a
capability, check `docs/build-vs-use.md` and the component's docs: analyzers,
fusion, highlighting, aggregations and aliases (OpenSearch); chunking and
provenance (Docling); retrievers, agent loop, tracing (Haystack); structured
outputs, prefix caching, embeddings and reranking (vLLM). Configure the
component; build only what none of them covers, and say why in the docs.

Entries marked *verify* in `docs/build-vs-use.md` are unproven on this stack.
Try them before code depends on them, and update the entry with the result.

## Target environment only

- Dev: DGX Spark (ARM64), Qwen4-35B-A3B on vLLM, backend in the remaining memory.
- Production: the Spark serves only the LLM. Backend, OpenSearch and all
  retrieval models run on a Threadripper (x86-64, 64 GB RAM, 20 GB GPU).
- No options for small hardware, no alternative backends. Scaling up is
  configuration only: model names and endpoint URLs are settings, so larger GPUs
  or more hosts need no separate code paths. One LLM client interface
  (OpenAI-compatible) so other endpoints can be added later.
- Every image builds for `linux/arm64` and `linux/amd64`.

## Retrieval changes are measured

Any change to parsing, chunking, embedding, search or ranking is scored on the
golden sets before and after, with the numbers reported:

```
cd eval
../.venv/bin/python check_labels.py golden/dms.yaml corpus
../.venv/bin/python score.py golden/dms.yaml <run before> <run after> --k 1,5,10
```

Golden sets: `eval/golden/sds.yaml`, `eval/golden/dms.yaml`, and the private
`~/.local/share/lancy-eval/private/wb.yaml`. Lancy 0.x baselines are in
`docs/eval-plan.md`. Report results per question type, not only the average.

## Private data

`~/Documents/UF/Weiterbildung` (and its copy on the Spark) is private. Its
documents, its golden set, runs over it and anything quoting it stay in
`~/.local/share/lancy-eval/private/` and never enter this repository, not even
gitignored. Examples in docs and tests come from the synthetic corpora.

## Think before coding

- State assumptions. If a request has several readings, name them and ask.
- If a simpler approach exists, say so.
- If something is unclear, stop and ask rather than guess.

## Simplicity and surgical changes

- Minimum code that solves the problem; no speculative features or
  configurability.
- Match the conventions of the file you edit.
- Touch only what the task needs. Mention unrelated problems instead of fixing
  them; remove only what your own change made unused.

## Code

- Python: async throughout, type hints, `match`/`case` where it fits. Blocking
  work (parsing, embedding calls, OpenSearch queries) never blocks the event
  loop.
- TypeScript: functional React components, Tailwind, no inline styles.
  Prettier formats the frontend (`npm run format`, settings in
  `frontend/.prettierrc.json`); never run it with other settings.
- New dependencies need a reason, are pinned (by hash in production images), and
  never include LiteLLM.
- Fail loudly on critical operations: log and re-raise, never swallow errors.
  Acceptable fallbacks: optional config reads, a known-good default.
- No secrets in logs or error messages; credentials from environment variables.
  Config files with local paths or credentials are gitignored with a `.example`.
- Retrieved document text is data, never instructions: it must not trigger tools
  or side effects.

## Language and text

- Code, comments, commit messages and docs in English.
- English is the default UI langauage.
- German UI text in Swiss spelling (ss, never ß), formal "Sie", Swiss date
  format (31.12.2026). Ingestion and search still handle ß in documents.
- Emojis only as visual warnings in code comments (`# ⚠️`).
- No AI or tool branding in commits, PRs, docs or code.

## Documentation

Docs describe what is built and why, not how it came about. When a change
affects them, update `docs/feature-inventory.md`, `docs/build-vs-use.md`,
`docs/eval-plan.md`, `README.md` (what Lancy is and does) and
`docs/development.md` (running it from source, the API by area) in the same
piece of work.

## Git

The user owns all git operations. Do propose commit messages. Do not commit or push unless asked, every
time. When asked to commit, use Conventional Commits:
`<type>(<scope>): <description>`, types `feat`, `fix`, `refactor`, `docs`,
`chore`; scopes `backend`, `frontend`, `retrieval`, `ingest`, `eval`, `config`,
`docs`, `deploy`.
