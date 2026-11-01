# Lancy (next)

Working folder for the next generation of Lancy: a RAG system built on Haystack 3,
OpenSearch, Turso and vLLM, aimed at retrieval quality on regulated
manufacturing documents (8D reports, specifications, SOPs) sourced from a DMS.

Not yet a git repository. The eval tools run in their own environment:
`uv venv .venv && uv pip install -r eval/requirements.txt`.

## Name

The product stays **Lancy**. This code base becomes the `lancy` repository and
starts at version 1.0. The current code base continues as Lancy 0.x and is
renamed `lancy-classic` when the new one takes over. Until then this folder is
called `lancy-next`.

## Contents

| Path | What |
|---|---|
| [docs/feature-inventory.md](docs/feature-inventory.md) | Every capability: carried over, reworked, new or dropped, with phase |
| [docs/eval-plan.md](docs/eval-plan.md) | Golden set format, metrics, corpora, comparison with Lancy 0.x |
| [docs/build-vs-use.md](docs/build-vs-use.md) | What each component provides, what Lancy builds, deployment |
| [BACKLOG.md](BACKLOG.md) | Next steps, open decisions, items to verify |
| `eval/golden/` | Golden question sets |
| `eval/corpus/` | Corpora that may be shared (synthetic, or reuse-permitted), with manifests |
| `eval/corpus_src/dms/` | Sources of the synthetic DMS corpus: `facts.yaml` plus one file per document |
| `eval/render_dms.py` | Renders the DMS sources into PDF, DOCX, XLSX, EML and scanned PDF |
| `eval/doctext.py` | Plain text of a corpus document, per format |
| `eval/check_labels.py` | Verifies that every evidence quote occurs in its document |
| `eval/score.py` | Scores retrieval runs against a golden set |
| `eval/run_lancy.py` | Lancy 0.x adapter: builds an eval KB, records Retrieval Probe runs |
| `eval/runs/` | Recorded runs |

Private documents and their golden sets never enter this folder; see the eval
plan.
