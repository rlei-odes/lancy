<p align="center">
  <img src="docs/assets/logo.png" alt="Lancy logo" width="96" height="96">
</p>

<h1 align="center">Lancy</h1>

<p align="center">
  <strong>Answers from your company's documents, every claim with the quote that backs it,<br>
  on your own hardware.</strong>
</p>

<p align="center">
  <a href="https://github.com/rlei-odes/lancy/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/rlei-odes/lancy?style=flat-square&color=3f7d3a"></a>
  <a href="https://github.com/rlei-odes/lancy/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/rlei-odes/lancy/ci.yml?branch=main&style=flat-square&label=CI"></a>
  <a href="LICENSE"><img alt="Licence: Apache 2.0" src="https://img.shields.io/badge/licence-Apache%202.0-3f7d3a?style=flat-square"></a>
  <a href="https://github.com/rlei-odes/lancy/pkgs/container/lancy-backend"><img alt="Container images for amd64 and arm64" src="https://img.shields.io/badge/image-amd64%20%7C%20arm64-3f7d3a?style=flat-square&logo=docker&logoColor=white"></a>
</p>

<p align="center">
  <a href="https://github.com/deepset-ai/haystack"><img alt="Haystack 3" src="https://img.shields.io/badge/Haystack-3-1c3d5a?style=flat-square"></a>
  <a href="https://github.com/opensearch-project/OpenSearch"><img alt="OpenSearch 3" src="https://img.shields.io/badge/OpenSearch-3-005eb8?style=flat-square&logo=opensearch&logoColor=white"></a>
  <a href="https://github.com/docling-project/docling"><img alt="Docling 2" src="https://img.shields.io/badge/Docling-2-5a3fc0?style=flat-square"></a>
  <a href="https://github.com/vllm-project/vllm"><img alt="vLLM" src="https://img.shields.io/badge/vLLM-served%20models-30a2ff?style=flat-square"></a>
  <a href="https://github.com/tursodatabase/turso"><img alt="Turso" src="https://img.shields.io/badge/Turso-app%20database-4ff8d2?style=flat-square&logo=turso&logoColor=black"></a>
  <a href="https://github.com/vercel/next.js"><img alt="Next.js 15" src="https://img.shields.io/badge/Next.js-15-000000?style=flat-square&logo=nextdotjs&logoColor=white"></a>
</p>

<p align="center">
  <a href="https://lancy.tech">Website</a> ·
  <a href="#features">Features</a> ·
  <a href="#install">Install</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#documentation">Documentation</a>
</p>

Lancy is an open-source, self-hosted assistant for the documents a manufacturer lives by: 8D
reports, specifications, SOPs, safety data sheets, manuals. It answers questions from them in
the language they are asked in, and every claim names its source and quotes it word for word,
so a reader can check the answer instead of trusting it. Where the documents say nothing, it
says so. The documents come from the DMS, pushed with their metadata; the models run on your
GPUs, and nothing leaves the network.

<p align="center">
  <img src="docs/assets/chat-dark.png" alt="Lancy chat: an answer with citation chips after each claim, and the cited passages in the documents panel" width="900">
</p>

## Features

### Answers you can check

- Each claim cites the passage it comes from with a verbatim quote, and each quote is checked
  against the passage it cites.
- "Insufficient evidence" is an answer of its own, and a partial answer says which part of the
  question the documents leave open.
- A citation viewer opens the cited PDF at the passage, with the quoted words marked; other
  formats show as parsed.
- An agent mode searches again for the parts of a question the first passages do not cover, and
  shows each search it made.
- Conversations with follow-up questions, answers streamed as they are written.

### Search that finds the right passage

- Hybrid search (keywords and meaning) over the knowledge base, then a cross-encoder that ranks
  the candidates; keyword search per language, with stemming and ß and ss treated alike.
- Questions in German, English, French or Italian find documents in any of them.
- Metadata filters per knowledge base: document type, release date and the fields your DMS
  supplies.
- Superseded and invalid revisions stay out of answers unless asked for, and are marked when
  they appear.
- Questions about chosen documents: up to ten documents found in the search, or named in an
  answer, read in full when they fit, else searched alone; the answer says which.
- Document search beside the chat: a new inquiry is a question or a search, saved in the history
  with its result. The search lists the
  matching documents with their type, DMS ID, release date and the best passage, documents
  named by the search words first; a click shows the passages found in a document, and the
  viewer opens it at them.

### Documents in

- A push API for the DMS: a file with its metadata per document, revision and version, a queue
  with progress, and endpoints that let a sync job reconcile what Lancy holds
  ([intake API](docs/intake-api.md)).
- PDF (with tables read by a vision model), DOCX, XLSX, PPTX, ODF, emails with their attachments,
  Markdown and text.
- Quality checks per document after parsing: text or table cells that went missing, garbled
  characters, empty or oversized chunks, shown to the admin instead of silently indexed.
- The same file pushed again is not indexed again; one file under several document IDs shows
  once in answers. Re-indexing after an upgrade replaces a document's passages, never
  duplicates them.

### Batch analysis

- The same questions put to many documents, each read in full, every answer with its quote;
  saved question sets, results per document.
- A direct mode that applies one instruction to each document, such as a rewrite, with the
  results downloaded as Markdown.

### Administration

- Knowledge bases with the directory groups that may read them; login with the company account
  over OpenID Connect (Entra ID, Keycloak) or LDAP.
- API tokens limited to knowledge bases and endpoints, an event log, usage and index statistics,
  data retention, and an Explorer to probe retrieval and browse chunks.
- English and German interface.

### Measured, not assumed

Every change to parsing, search or ranking is scored on golden question sets before it ships. On
the synthetic DMS set (143 questions over 72 documents in four languages) the evidence is in the
top ten passages for 96 % of the questions ([eval plan](docs/eval-plan.md)).

## Install

Lancy runs on two machines, or one large one:

- **An LLM host** serving the language model (Qwen4-35B-A3B) on vLLM, for example an NVIDIA DGX
  Spark ([LLM host](docs/deployment/llm-host.md)). Any OpenAI-compatible endpoint with tool calls
  and JSON-schema output works ([tested models](docs/deployment/llm-host.md#tested-models)).
- **An app host** with one NVIDIA GPU for the web app, the API, the ingest worker, OpenSearch
  and the retrieval models. With 20 GB of GPU memory, the reranker and table reader move to the
  LLM host ([choose the layout](docs/deployment/README.md)).

Install on the app host in seven steps, described in full in
[docs/deployment/app-host.md](docs/deployment/app-host.md): files, certificate, model weights,
settings, images, first admin, start. The images come from GHCR, public, for amd64 and arm64
(`docker compose pull`). Then point the DMS at the intake API, or push documents with
[examples/push_document.py](examples/push_document.py).

## How it works

Docling parses each document into its structure (headings, tables, pages) and Lancy chunks along
it. OpenSearch holds the chunks with their embeddings and searches by keyword and by meaning at
once. A cross-encoder reranks the candidates, and the LLM writes the answer as claims with
quotes, held to a JSON schema. Haystack ties the steps together; vLLM serves every model; Turso
keeps users, conversations, intake records and answer records. What each component provides and
what Lancy builds itself: [docs/build-vs-use.md](docs/build-vs-use.md).

## Documentation

| | |
|---|---|
| [Deployment](docs/deployment/README.md) | Layouts, the LLM host, the app host, upgrades and backups |
| [Intake API](docs/intake-api.md) | Pushing documents from a DMS: identity, versions, metadata, jobs |
| [Features](docs/feature-inventory.md) | Every capability with its phase |
| [Components](docs/build-vs-use.md) | What each component provides, what Lancy builds |
| [Evaluation](docs/eval-plan.md) | Golden sets, metrics and every measured result |
| [Development](docs/development.md) | Running from source, the API by area, checks and releases |
| [Backlog](BACKLOG.md) | Next steps and open decisions |
| [Security](SECURITY.md) | Supported versions and reporting a vulnerability |

Bugs and security issues: [GitHub issues](https://github.com/rlei-odes/lancy/issues).

## Licence

[Apache License 2.0](LICENSE).
