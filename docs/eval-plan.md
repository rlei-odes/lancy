# Eval Plan

The golden set is the instrument every retrieval decision is judged by:
chunking strategy, parser, embedder size, reranker, contextual blurbs, agent
loop. It is also how the new stack is compared with Lancy 0.x.

## What gets measured

Retrieval and generation are scored separately.

**Retrieval** (deterministic, cheap, run on every change):

| Metric | Definition |
|---|---|
| Evidence recall@k (k = 5, 10, 20) | Share of a question's evidence groups satisfied within the top k passages, averaged over questions |
| Full recall@k | Share of questions with *all* evidence groups satisfied within k |
| MRR | Reciprocal rank of the first passage that satisfies any group |
| nDCG@10 | Each satisfied group counts once, at the rank where it is first satisfied; the ideal assumes one group per passage, so the value is capped at 1 |
| Document recall@k | Like evidence recall, matched on the document only; tells retrieval misses from chunking misses |

Questions with `must_abstain: true` and no evidence are excluded from retrieval
metrics. Every report breaks results down by question `type` and `lang`, because
an average hides a regression in one category.

**Generation**: answer correctness, faithfulness, citation precision and recall,
abstention accuracy. The LLM judge is calibrated against human labels before
its scores gate anything. Until then `eval/score_answers.py` measures what needs
no judge, per question type:

| Metric | Definition |
|---|---|
| Abstain | `must_abstain` questions answered with status insufficient evidence |
| Answered / Complete | other questions not answered with insufficient evidence / answered with status answered (the model's own judgement) |
| Facts / Correct | share of the question's `key_facts` found in the text of the answer's claims / questions with all of them found |
| Shown R | evidence groups satisfied by the passages the model was shown: the retrieval ceiling of the answer |
| Cited R | evidence groups satisfied by the passages the answer cites |
| Quote | citations whose quote occurs in the cited passage (letters and digits) |
| Cit. doc | citations to a document of the question's evidence; a lower bound of citation precision, since other documents can support a claim too |

**Batch analysis** (`lancy.analysis`, the whole document as context):
`eval/golden/batch.yaml` puts typed questions to whole documents (8D
reports of `dms2-all`, safety data sheets of `sds-all`); `eval/run_batch.py` records runs through
`POST /api/v1/kbs/{kb}/analyze`, `eval/score_batch.py` scores them per set
and question type:

| Metric | Definition |
|---|---|
| Correct | answers matching the label: a boolean or choice exactly, a number within 0.5 %, a text containing every key fact; null where the document does not state it |
| Null right | of the questions the document does not answer, those answered null |
| Missed | of the questions the document answers, those answered null |
| Quote | of the answers given, those whose quote the server found in the document |

A label per document and question: `answer` (null: not stated) or, for text
questions, `facts` (key facts as in the answer labels); `accept` for further
right answers (null where the document implies the answer without stating
it, as "not classified" for a signal word); `quote`, the evidence, which
`score_batch.py --check corpus` finds in the document with the matching
rule below. A question without a label for a document is not scored there.

**Agent loop:** retrieval metrics are computed over the set of passages the agent
actually read, plus step count and latency. The loop is non-deterministic, so it
runs three times per eval and reports the spread.

## Label format

Evidence is labelled as **document + quoted span**, never as chunk IDs. Chunk IDs
change with every chunking strategy, and comparing strategies is the point. The
same labels score Lancy 0.x and the new stack.

```yaml
corpus: sds
questions:
  - id: sds-005
    question: Welche Produkte sind beim Transport Gefahrgut der Klasse 3?
    lang: de                 # language of the question
    type: aggregation        # see taxonomy below
    answer: HygiaSept (UN 1987) und KlarGlanz (UN 1993).
    must_abstain: false      # optional, default false
    notes: ...               # optional: why the question exists, known traps
    key_facts:               # what a correct answer must state; a list item is satisfied by any one alternative
      - "UN 1987"
      - ["UN 1993", "UN1993"]
    evidence:                # all groups are required
      - any_of:              # any one item satisfies the group
          - {doc: sds/de/SDB_HygiaSept_Flaechendesinfektion.pdf, page: 2, quote: "UN-Nummer: UN 1987"}
          - {doc: sds/en/SDS_HygiaSept_Surface_Disinfectant.pdf, quote: "UN number: UN 1987"}
      - any_of:
          - {doc: sds/de/SDB_KlarGlanz_Glasreiniger.pdf, page: 2, quote: "UN-Nummer: UN 1993"}
```

- `doc` is relative to the corpus root. Basenames are unique across a corpus, so
  systems that only report a filename (Lancy 0.x) can be mapped back.
- `page` is optional and only meaningful for paginated formats. Other locators
  (`sheet`, `cells` for XLSX; `part` for an EML attachment) are added with the
  formats that need them.
- `any_of` covers facts stated in more than one place, such as the German and
  English version of the same sheet.
- `quote` is verbatim document text, kept short: the smallest span that proves
  the fact.
- `key_facts` is the deterministic correctness label for answers: short strings
  or numbers, preferably language-neutral (numbers, IDs, names, dates), each
  of which a correct answer must contain. Words and dates get alternatives in
  the languages an answer may come in, since the model does not always answer
  in the question's language. For a conflict question the key fact is the
  current value; naming the superseded one is not required. Questions with
  `must_abstain: true` have none; they are scored by Abstain. Key facts are
  matched against the text of the answer's claims (not their quotes) with the
  quote normalization, and a comma between two digits counts as a decimal
  point ("4,5" = "4.5"). They are a lower bound: they show that a correct
  answer states what it must, not that it claims nothing wrong.
  `check_labels.py` checks that every golden answer contains its own key
  facts.

### Matching rule

Both sides are normalized the same way:

- NFKC and case-folding
- dash variants (en dash, em dash, minus sign, …) mapped to a hyphen, and
  quotation mark variants („“ « » ‘ ’ …) to plain quotes; parsers substitute
  them for one another
- markup characters `|`, `*`, `#` and backticks removed, so a quote matches a
  table row however the parser serializes the cells
- **all whitespace removed**, so text-layer artefacts ("V erwendungen",
  "glo ves") and line breaks do not cause false misses

A passage satisfies an evidence item when it comes from the same document and
contains the normalized quote. A passage search shows once for several
documents with the same file (`also_in`, `search.collapse`) comes from each of
them. The private set has 27 files stored more than once; SDS and DMS none. A passage holding a contiguous run of at least
half the quote counts as a *split hit*. Split hits are reported separately: they
are a direct signal that chunk boundaries cut through facts.

`eval/check_labels.py` checks that every quote occurs in its document (and page),
using the same normalization. Run it whenever a golden set changes. Document text
comes from `eval/doctext.py`: PDF page text plus each table row with its cells
joined (page text interleaves the lines of wrapped cells), DOCX paragraphs and
tables, XLSX rows, EML body plus the text of every attachment. Scanned PDFs have
no text layer; their text comes from the corpus manifest.

## Question taxonomy

Target mix for the first 200 questions:

| Type | What it tests | Share |
|---|---|---|
| `single_hop` | one fact, one place | 20 % |
| `table` | value inside a table row or cell | 15 % |
| `exact_id` | part numbers, document numbers, CAS/UN numbers, revision codes | 10 % |
| `multi_hop` | chain across documents (complaint → 8D → change notice → SOP) | 10 % |
| `aggregation` | "which products / all documents that …" | 8 % |
| `cross_lingual` | question language differs from document language | 10 % |
| `conflict` | sources disagree, or a superseded revision says something else | 7 % |
| `attribution` | text repeated across documents; only the right document counts | 5 % |
| `metadata` | version, date, author, status | 5 % |
| `unanswerable` | not in the corpus, or explicitly omitted; must abstain | 10 % |

Languages: German (Swiss spelling in questions), English, French, Italian.
German and English dominate, as in the target DMS.

Access-restricted questions: every answerable question of a golden set, asked
by an account without access to the KB that holds the answer, must return
nothing (`eval/check_access.py`): the retrieval probe and the answer endpoint
refuse the KB as unknown, and a search in a KB the account may read returns
no passage of the question's evidence documents. Results per question type.

### Follow-ups

`eval/golden/dms-followups.yaml` holds chains of questions asked in one
conversation, as a user asks them in the chat. Each turn is labelled like a
question of `dms.yaml` (evidence, key facts, `must_abstain`), and a turn
after the first names the turn it follows (`follows: dmsf-01-1`): it is only
answerable from what came before. The types say what the turn tests:

| Type | What it tests |
|---|---|
| `chain_start` | the first turn, a question of its own |
| `follow_up_reference` | refers back ("that", "this batch", "there") to a case or fact named earlier |
| `follow_up_aspect` | another fact about the same case or document |
| `topic_switch` | a new subject in the same conversation; the earlier turns must not pull the search or the answer off course |
| `follow_up_unanswerable` | refers back, and the documents do not answer it; must abstain |

`run_answers.py --conversations` asks each chain through the conversation
endpoints (a new conversation for a turn without `follows`), and
`score_answers.py` scores the turns like any other answers, per type.

## Corpora

| Corpus | Content | In the repo |
|---|---|---|
| `sds` | 10 synthetic safety data sheets, German and English (from Lancy's test set); `sds.manifest.yaml` gives each sheet's type, language and revision date | yes |
| `primepack` | Lancy 0.x demo dataset from the original SDSC project (`lancy/data/`): 35 files on packaging supplier claims, 5 existing Q&A. Its own `ART_` documents are synthetic; the rest are real third-party PDFs (tesa, GHG Protocol, EPDs) | Q&A yes; the third-party PDFs only after their licenses are checked |
| `dms` | synthetic DMS corpus of a food processing machine manufacturer, 72 documents (below) | yes: sources, renderer and rendered files |
| `public` | public regulatory and standards documents | manifest + fetch script only; files downloaded, never committed |
| `private` | real documents, kept outside the repository | **never**; golden set and manifest live outside the repo |

**Document names.** A corpus KB ingested with its manifest names each
document by the manifest's title with the file name after it, as a DMS push
does (`parsing.doc_title`); KBs ingested earlier (among them `dms2-all` and
`sds-all` on the Spark) carry the file name alone. The name feeds keyword
search, the embeddings and the reranker, so runs are compared on KBs ingested
the same way. Titles over file names were not measured: a document's title is
taken to name it better than its file name.

### Synthetic DMS corpus

A corpus written for the eval. It stands in for a regulated manufacturer's DMS
without copying any real one, so it can be public. Everything in it is
fictional; email addresses use the reserved `.example` domain.

The company, Kandria Foodtec AG, is a Swiss manufacturer of food processing
machines selling to food producers in Switzerland and the EU. That brings the
regulation a real DMS reflects: the EU Machinery Regulation (operating
instructions in the buyer's language, declarations of conformity, risk
assessment), food contact materials (EC 1935/2004), hygienic design and cleaning.

**Machines**, each with assemblies the documents refer to (upper part, drive
unit, control system, software, frame):

| Machine | Type |
|---|---|
| KS 350 | high-performance slicer |
| KM 200 | 200-litre mixer with gearbox and hydraulic tilting |
| KB 600 | hygienic belt conveyor, 2–12 m |
| KD 40 | piston depositor with temperature-compensating software |

**Quality complaints**, with the outcomes a real register shows:

| Complaint | Machine, assembly | Fault | Outcome |
|---|---|---|---|
| QC-2026-031 | KS 350, blade | metal fragments in sliced salami | resolved: blade too soft and chipped by a steel scraper; spec Rev C, ECN-2026-014 |
| QC-2026-034 | KM 200, gearbox seal | oil leak | resolved: supplier delivered NBR instead of FKM |
| QC-2026-038 | KM 200, lid hinge | two broken screws | root cause not confirmed; three suspected causes, under observation |
| QC-2026-040 | KS 350, toothed belt | belt torn after 1411 h | resolved: the service work instruction gave 120 Hz belt tension instead of 85 Hz; WI-SRV-011 Rev B, new belt part, ECN-2026-016 |
| QC-2026-041 | KB 600, drive bearing | vibration and noise | partially resolved: bearing replaced, vibration still above limit, open |
| QC-2026-045 | KD 40, software | overdosing of cold product | resolved: sign error in KD-SW 2.8, fixed in 2.9 |
| QC-2026-047 | KS 350, HMI | screen freezes | open: suspected EMC interference, not reproduced |

Three minor complaints (transport damage, missing manual language) fill out the
register.

**Documents.** 72 files: 34 PDF (2 of them scans without a text layer), 18 DOCX,
12 XLSX, 8 EML with PDF, XLSX and JPG attachments. Languages: 47 German, 17
English, 6 French, 2 Italian, plus an Italian lab report attached to the Italian
complaint. 6 documents are superseded revisions, kept next to the revision
that replaced them, as a DMS keeps them.

| Document type | Formats | Languages |
|---|---|---|
| Operating manuals (4 machines) | PDF | DE, EN, FR |
| Product data sheets, part specifications | PDF | DE, EN |
| Spare parts lists, one sheet per assembly | XLSX | DE, EN |
| FMEA, risk assessment (ISO 12100) | XLSX | DE |
| SOPs and work instructions, current and superseded revisions | DOCX, PDF | DE, FR |
| Declarations of conformity (4 machines), food-contact and supplier declarations | PDF | DE, EN |
| Material certificates EN 10204 3.1 | scanned PDF | DE, EN |
| Customer complaints, including a reply thread with quoted messages | EML | DE, EN, FR, IT |
| 8D reports | DOCX, PDF | DE, EN |
| Change notices | PDF | DE |
| Service reports | DOCX | DE, EN, FR, IT |
| Complaint register (current and a half-year snapshot), training matrix, incoming inspection plan, gauge list, software status of field machines | XLSX | DE |
| Torque standard, product settings, approved cleaning agents (long tables) | PDF | DE |
| Software release notes, current and superseded | PDF | EN |

**Traps built in on purpose:**
- the blade specification in Rev B (superseded) and Rev C with changed hardness
  and inspection interval; the German manual (2025) still gives the old 500 h,
  the French one (2026) the new 250 h
- general safety sections word for word identical across the manuals
- part numbers that differ by one swapped digit (3501-1104 / 3501-1140,
  2002-2114 / 2002-2141)
- a thread where facts sit only in a quoted earlier message
- facts that exist only in an attachment (Italian lab report, weight log XLSX)
  or only in a scan
- a suspected cause that must not be reported as confirmed, and a planned test
  whose result does not exist yet
- the chain complaint → 8D → FMEA → change notice → spec and SOP revisions →
  training matrix, and two more: the torn belt (complaint with a fault log
  attachment → service report → 8D → change notice → work instruction Rev A
  and Rev B → inspection plan → gauge list) and the seal (8D → change notice →
  inspection plan → gauge list)
- superseded revisions next to current ones (cleaning SOP, hinge SOP, belt
  work instruction, KD-SW 2.8 release notes, a register snapshot), and current
  documents that a later change notice made outdated (the KS 350 spare parts
  list and manuals still name the blocked belt 3502-2210)
- boilerplate repeated with different values: four declarations of
  conformity, two food-contact declarations
- long tables where the answer is one row or one cell: two torque tables with
  the same row labels, 24 product settings, inspection plan, gauge list with
  near-identical instruments, software status per serial number
- a German customer whose documents spell with ß (Großmann, gemäß), asked
  about in Swiss spelling
- two unexpected facts inside sections about something else (a cherry harvest
  in the torque standard, a pear tree in the release notes), each asked in the
  document's language and in another one
- overview chunks that name the customer or machine of a question but not the
  answer (8D cover tables, service report headers, declaration headers),
  marked in the questions' `notes`

**Source and rendering.** `eval/corpus_src/dms/facts.yaml` is the single source
of truth. Each document is one source file there: Markdown with front matter for
PDF, DOCX and scans; YAML for XLSX and EML. `eval/render_dms.py` renders them
into `eval/corpus/dms/` (fpdf2, python-docx, openpyxl, Pillow for scans and
photos) and writes `eval/corpus/dms.manifest.yaml` with DMS-style metadata per
document: number, title, type, revision, status, language, date. The manifest
feeds the intake push (`push_dms.py`) and the metadata of the corpus KBs
(`python -m lancy.metadata --manifest`).

### Public documents

Candidates, each verified for reuse terms before it enters the manifest:

| Source | Examples | Basis for reuse |
|---|---|---|
| EUR-Lex | REACH Annex II (the SDS format), Machinery Regulation (EU) 2023/1230, MDR (EU) 2017/745 | Commission Decision 2011/833/EU; every EU language, so a natural multilingual parallel corpus |
| Fedlex | Chemicals Ordinance (ChemV), Product Safety Act (PrSG) | official texts are not protected by copyright (Art. 5 URG); DE, FR, IT |
| US federal | 21 CFR Part 820, FDA guidance documents, NASA workmanship standards (NASA-STD-8739.x), MIL-STD-1629A (FMEA) | US government works; table-heavy |

The manifest records URL, SHA-256, license basis and retrieval date. The fetch
script verifies hashes and refuses files whose hash changed.

### Private documents

The private corpus holds about 4,500 files: PDF (~400), DOCX
(~140), PPTX, XLSX, legacy `.doc`/`.ppt`, and many CSV and media files that are
excluded. Lancy 0.x indexes it as `wb-local` (509 files), and the new stack ingests the same folder. Its golden set and file manifest live in
`~/.local/share/lancy-eval/private/`, outside every repository. The harness takes
`--corpus-root` and `--golden` as paths, so nothing private ever needs to be
inside the repo, not even gitignored.

**Ingest quality checks** (`lancy.quality`, run from the parse cache with
`python -m lancy.quality /corpus --out data/quality-wb-all.json` on the Spark;
the report with its samples stays there). The thresholds are set on this set;
the synthetic corpora (SDS, DMS) warn on nothing. Over 539 documents of the
private set (34 more not in the parse cache), with pypdfium2 and the table
reader:

| Check | Documents warned | Found |
|---|---|---|
| Table cells missing from their table's chunks | 5 | 8 of 69,405 cells |
| Damaged characters (U+FFFD, private-use glyphs inside words) | 3 | 31 + 19 |
| Empty chunks (only a heading) | 6 | 10 of 30,954 chunks |
| Single-character lines | 1 | 722 lines |
| Dense chunks (more than 8 characters per token) | 1 | 1 |
| Text in no chunk, characters inside numbers, oversized chunks | 0 | 0 |

What the thresholds leave out, and why: page-header and footer tables (317)
are not chunked by design; DOCX tables nested in a group (578) are chunked as
part of the group, so their cells are looked for in the whole document;
long cells split over chunks or serialized in another order (77) are checked
word by word; private-use glyphs at the start of a line or standing alone
(705 of 736) are symbol-font bullets. 1,316 headings are in no chunk (one
heading per level), counted but not warned about.

## Comparing with Lancy 0.x

Both systems ingest the same corpus and are scored by the same harness against
the same golden sets.

- **Lancy 0.x adapter** (`eval/run_lancy.py`): `setup` creates a KB with the
  embedding and chunking settings of a reference KB, uploads the corpus with the
  corpus-relative path as `document_id` and `eval_doc`, and activates it. Upload
  failures are read from the ingest event log and retried (`fill` repeats this
  for an existing KB); Lancy's failed-files list does not record crashed
  uploads. `run` queries the Retrieval Probe (`POST /api/v1/rag/retrieve`) per
  question: hybrid search with or without LLM reranking, at most 12 passages
  without reranking and 18 with it. The probe skips HyDE, query expansion and
  keyword extraction, so it measures Lancy's core retrieval, and k stops at 10.
- **New stack adapter** (`eval/run_next.py`): queries the Retrieval Probe
  (`POST /api/v1/retrieve`) per question and records the top 20 passages with
  their corpus-relative document, with `--pipeline lancy-rrf|lancy-minmax` for
  the fusion and `--rerank` for the cross-encoder.

The comparison runs at three points: Lancy 0.x as the baseline, the new P0 core
(structure-aware chunks, hybrid, cross-encoder), and P0 plus contextual blurbs
and the agent loop.

```
pip install -r requirements.txt
python render_dms.py
python check_labels.py golden/sds.yaml corpus
python run_lancy.py setup --corpus-root corpus --subset sds --name eval_sds --like wb-local
python run_lancy.py run --golden golden/sds.yaml --kb eval-sds --rerank --out runs/lancy-sds-rerank.json
python score.py golden/sds.yaml runs/lancy-sds.json runs/lancy-sds-rerank.json --k 1,5,10
```

## Status

- `eval/golden/sds.yaml`: 18 seed questions over the SDS corpus, all quotes
  verified. Covers every type except `multi_hop` (needs the DMS corpus); includes
  a cross-version conflict (Polarix exposure limit: 10 ml/m³ in the German sheet,
  20 ppm in the English one) and a ß/ss folding case.
- Lancy 0.x baseline on `sds` (KB `eval-sds` on the Spark: bge-m3, Docling,
  `max_chunk_tokens` 2000, like `wb-local`):

  | Run | R@1 | R@5 | R@10 | MRR | nDCG@10 |
  |---|---|---|---|---|---|
  | hybrid | 0.48 | 0.97 | 1.00 | 0.77 | 0.80 |
  | hybrid + Gemma reranking | 0.72 | 1.00 | 1.00 | 0.92 | 0.94 |

  The SDS corpus is too small and too clean to separate systems on recall:
  Lancy 0.x already finds every evidence group in the top 5. It stays as a smoke
  test.
- New stack, P0 core on `sds` (KB `sds`, same settings as on `dms` below):

  | Run | R@1 | R@5 | R@10 | MRR | nDCG@10 |
  |---|---|---|---|---|---|
  | hybrid, RRF | 0.22 | 0.63 | 0.82 | 0.51 | 0.54 |
  | hybrid, min-max | 0.33 | 0.63 | 0.94 | 0.55 | 0.62 |
  | hybrid, RRF + Qwen3 reranking | 0.33 | 0.94 | 1.00 | 0.65 | 0.73 |
  | hybrid, min-max + Qwen3 reranking | 0.33 | 0.94 | 1.00 | 0.64 | 0.72 |

  With reranking, recall reaches Lancy 0.x's (R@10 1.00), but ranking is well
  below it: R@1 0.33 against 0.48 (hybrid) and 0.72 (Gemma reranking). The
  right sheet is always retrieved (Doc@10 1.00); the evidence passage is often
  not first. HTML-escaped chunk text ("&gt; 13") cost R@10 0.12 here before
  `escape_html` was switched off.
- `eval/golden/dms.yaml`: 150 questions over the DMS corpus (143 with
  evidence), 265 quotes and 218 key facts verified. Split as in the taxonomy:
  30 `single_hop`, 22 `table`, 15 each `exact_id`, `multi_hop`,
  `cross_lingual` and `unanswerable`, 12 `aggregation`, 11 `conflict`, 8
  `attribution`, 7 `metadata`; 60 German, 56 English, 19 French, 15 Italian.
  15 must abstain, 8 of them with evidence of what the documents do say.
  `dms-001` to `dms-048` are the first set; the tables below for the KB `dms`
  are scored on those, over the 50-document corpus. The 150 questions are
  scored on the KB `dms2` (72 documents).
- `eval/golden/dms-followups.yaml`: 7 chains of 4 turns over the DMS corpus
  (two English, two German, one each French, Italian and English), 56 quotes
  and 44 key facts verified. Each turn takes the evidence of a `dms.yaml`
  question (named in its `notes`), reworded as a follow-up: 7 `chain_start`,
  10 `follow_up_reference`, 8 `follow_up_aspect`, 1 `topic_switch`, 2
  `follow_up_unanswerable`.
- Lancy 0.x baseline on `dms` (KB `eval-dms`, same settings):

  | Run | R@1 | R@5 | R@10 | Full@10 | Doc@10 | MRR | nDCG@10 |
  |---|---|---|---|---|---|---|---|
  | hybrid | 0.40 | 0.67 | 0.79 | 0.76 | 0.95 | 0.56 | 0.60 |
  | hybrid + Gemma reranking | 0.84 | 0.93 | 0.93 | 0.91 | 0.98 | 0.92 | 0.91 |

  Without reranking, multi-hop (R@10 0.58) and cross-lingual questions (0.67)
  are weakest. Gemma reranking over 18 candidates closes most of it; it is the
  bar a cross-encoder has to clear at a fraction of the cost. Four questions
  stay incomplete with reranking:
  - `dms-012`: the scanned certificate is found, but OCR read the table column
    by column, so "Elongation A80" and "48 %" end up far apart.
  - `dms-021`, `dms-023`: the first half of the answer ranks first, the second
    half (another document, or another section of the same report) is not
    retrieved. This is what the agent loop and section expansion target.
  - `dms-038`: the outdated German manual, which shows the conflict, is not
    retrieved.
- New stack, P0 core on `dms` (KB `dms`: Docling 2.145, HybridChunker at 512
  tokens with tables as compact Markdown, Qwen3-Embedding-4B, OpenSearch
  hybrid over BM25 per language analyzer plus k-NN; reranking with
  Qwen3-Reranker-4B over 50 hybrid candidates):

  | Run | R@1 | R@5 | R@10 | Full@10 | Doc@10 | Split@10 | MRR | nDCG@10 |
  |---|---|---|---|---|---|---|---|---|
  | hybrid, RRF | 0.27 | 0.59 | 0.80 | 0.76 | 0.93 | 0.07 | 0.45 | 0.52 |
  | hybrid, min-max | 0.29 | 0.73 | 0.82 | 0.78 | 0.93 | 0.07 | 0.48 | 0.55 |
  | hybrid, RRF + Qwen3 reranking | 0.61 | 0.82 | 0.88 | 0.85 | 0.99 | 0.07 | 0.76 | 0.77 |
  | hybrid, min-max + Qwen3 reranking | 0.58 | 0.82 | 0.88 | 0.85 | 0.98 | 0.07 | 0.75 | 0.76 |

  Hybrid recall matches Lancy 0.x hybrid (R@10 0.80–0.82 vs 0.79) and is
  higher on cross-lingual questions (0.83 vs 0.67); ranking is lower before
  reranking (nDCG@10 0.52–0.55 vs 0.60). With the cross-encoder the new stack
  is above Lancy 0.x hybrid but below Lancy 0.x with Gemma reranking (R@10
  0.88 vs 0.93, nDCG@10 0.77 vs 0.91). By type after reranking: `table` 0.67
  and `metadata` 0.50 (both mostly split hits, a fact cut by a chunk
  boundary), `multi_hop` 0.67; every other type at 0.88–1.00. Incomplete at
  k=10: the four Lancy 0.x misses (`dms-012`, `-021`, `-023`, `-038`) plus
  `dms-015` (FMEA row split), `dms-020` and `dms-042` (passages indexed
  intact, reranked below 10).

  Tables are serialized as Markdown rows: HybridChunker's default
  ("row, column = value" triplets) scores R@10 0.61 with otherwise identical
  settings, because a quoted row no longer appears as contiguous text.
- New stack with the Lancy 0.x keyword-search lessons (file name and heading
  path in a `search_text` field, BM25 `b = 0.6`) and the document title in the
  embedding text, hybrid only, against Lancy 0.x hybrid. The runs above used
  512-token chunks and content-only keyword search.

  | Corpus, run | R@1 | R@5 | R@10 | MRR | nDCG@10 |
  |---|---|---|---|---|---|
  | `dms`, Lancy 0.x hybrid | 0.40 | 0.67 | 0.79 | 0.56 | 0.60 |
  | `dms`, 512 tokens, min-max | 0.36 | 0.74 | 0.82 | 0.54 | 0.59 |
  | `dms`, 1024 tokens, min-max | 0.39 | 0.73 | 0.86 | 0.57 | 0.63 |
  | `dms`, 2048 tokens, min-max | 0.40 | 0.74 | 0.86 | 0.57 | 0.63 |
  | `dms`, 1024 tokens, RRF | 0.38 | 0.64 | 0.82 | 0.55 | 0.60 |
  | `sds`, Lancy 0.x hybrid | 0.48 | 0.97 | 1.00 | 0.77 | 0.80 |
  | `sds`, 1024 tokens, min-max | 0.61 | 0.88 | 0.91 | 0.78 | 0.82 |
  | `sds`, 1024 tokens, RRF | 0.49 | 0.84 | 0.91 | 0.74 | 0.76 |

  Without the title in the embedding text, `dms` at 1024 tokens with min-max
  scores R@1 0.34 / nDCG@10 0.60 and `sds` R@1 0.39 / nDCG@10 0.71. Chunk size
  does not change `sds` (16 section chunks per sheet at every size: HybridChunker
  merges small chunks only under the same heading). The two `sds` questions
  still incomplete at k=10 ask for products by a property ("which products are
  dangerous goods of class 3"), answered by one row in one small section.
  With Qwen3 reranking (RRF, 1024 tokens, title embedded) `dms` reaches R@10
  0.93 and nDCG@10 0.80 (Lancy 0.x with Gemma reranking: 0.93 / 0.91).
  With the title in its own keyword field scored by `cross_fields` (boost 1)
  instead of mixed into the chunk text: `sds` R@1 0.67, R@5 0.88, R@10 0.91,
  MRR 0.82, nDCG@10 0.85; `dms` R@1 0.37, R@5 0.73, R@10 0.86, MRR 0.56,
  nDCG@10 0.62 (hybrid min-max).
  Defaults: 1024 tokens, title embedded and in its own keyword field, min-max
  fusion.
- Private golden set `~/.local/share/lancy-eval/private/wb.yaml`: 34 questions
  over 22 documents (ISO 27001, HSLU regulations in German and English, a course
  schedule, case studies, ITIL glossary, own module reports, MIT course material,
  slides), 44 quotes verified. Runs are stored in the same private folder.
  Lancy 0.x baseline on `wb-local`:

  | Run | R@1 | R@5 | R@10 | Full@10 | Doc@10 | MRR | nDCG@10 |
  |---|---|---|---|---|---|---|---|
  | hybrid | 0.50 | 0.78 | 0.80 | 0.78 | 0.95 | 0.65 | 0.68 |
  | hybrid + Gemma reranking | 0.76 | 0.83 | 0.83 | 0.81 | 0.95 | 0.83 | 0.82 |

  The real corpus is the hardest of the three: reranking helps ranking, but
  recall stays at 0.83, mostly from parsing. Document recall is 0.95, so the
  right document is usually found while the passage is damaged:
  - ISO 27001 Annex A: the indexed table cells are truncated (the Docling defect
    recorded in Lancy 0.x's backlog), so the controls' full text is not in the
    index.
  - A typographic apostrophe in an amount is decoded as a different glyph.
  - Rotated slide text is scrambled.
  - An English question about the German ISO standard does not find it, and the
    second document of a two-part question is not retrieved.
- New stack on `wb-local` (KB `wb`, current defaults: 1024 tokens, title
  embedded and in its own keyword field, `b = 0.6`; 539 of 542 files ingested,
  3 DOCX files Docling cannot open; 28,246 chunks, median 243 tokens, p95 988):

  | Run | R@1 | R@5 | R@10 | Full@10 | Doc@10 | MRR | nDCG@10 |
  |---|---|---|---|---|---|---|---|
  | hybrid, min-max | 0.55 | 0.73 | 0.77 | 0.75 | 0.95 | 0.67 | 0.69 |
  | hybrid, RRF | 0.55 | 0.72 | 0.77 | 0.75 | 0.92 | 0.67 | 0.69 |
  | hybrid, RRF + Qwen3 reranking | 0.69 | 0.86 | 0.88 | 0.88 | 1.00 | 0.78 | 0.81 |
  | hybrid, min-max + Qwen3 reranking | 0.69 | 0.83 | 0.88 | 0.88 | 1.00 | 0.78 | 0.81 |

  Hybrid against Lancy 0.x hybrid: ranking slightly higher (R@1 0.55 vs 0.50,
  nDCG@10 0.69 vs 0.68), recall slightly lower (R@10 0.77 vs 0.80, one
  question in 32). With Qwen3 reranking recall is above Lancy 0.x with Gemma
  reranking (R@10 0.88 vs 0.83, Doc@10 1.00 vs 0.95) and ranking about equal
  (nDCG@10 0.81 vs 0.82), R@1 lower (0.69 vs 0.76). Four questions stay
  incomplete with reranking, two of them also for Lancy 0.x (the ISO 27001
  Annex A cells that Docling's standard pipeline truncates).
- Current defaults on all three corpora: min-max hybrid, then Qwen3-Reranker-4B
  over 50 candidates, each scored with its document title, under a domain
  instruction. Against Lancy 0.x with Gemma reranking:

  | Corpus, run | R@1 | R@5 | R@10 | Doc@10 | MRR | nDCG@10 | rerank ms, median |
  |---|---|---|---|---|---|---|---|
  | `sds`, Lancy 0.x + Gemma | 0.72 | 1.00 | 1.00 | — | 0.92 | 0.94 | — |
  | `sds`, new | 0.77 | 1.00 | 1.00 | 1.00 | 0.96 | 0.96 | 540 |
  | `dms`, Lancy 0.x + Gemma | 0.84 | 0.93 | 0.93 | 0.98 | 0.92 | 0.91 | — |
  | `dms`, new | 0.69 | 0.90 | 0.96 | 0.99 | 0.85 | 0.86 | 1,160 |
  | `wb-local`, Lancy 0.x + Gemma | 0.76 | 0.83 | 0.83 | 0.95 | 0.83 | 0.82 | — |
  | `wb-local`, new | 0.75 | 0.88 | 0.88 | 1.00 | 0.83 | 0.84 | 2,250 |

  Recall is above Lancy 0.x on all three; ranking is above on `sds`, equal on
  `wb-local` and below on `dms` (R@1 0.69 vs 0.84). Rerank latency is on the
  Spark next to Gemma; Lancy 0.x's reranking latency was not recorded.
  Without the title in the reranker input, `sds` R@1 is 0.39: the reranker
  cannot tell the sheets' identical sections apart.
- Table reader (`TABLE_VLM`: PaddleOCR-VL reads each PDF table region, words
  taken from the text layer where they differ; see
  [build-vs-use.md](build-vs-use.md)) against the current defaults, through
  the normal ingest:

  | Corpus, run | R@1 | R@5 | R@10 | MRR | nDCG@10 |
  |---|---|---|---|---|---|
  | `sds`, hybrid | 0.69 | 0.88 | 0.94 | 0.85 | 0.87 |
  | `sds`, hybrid, table reader | 0.69 | 0.88 | 0.94 | 0.85 | 0.87 |
  | `sds`, reranked | 0.77 | 1.00 | 1.00 | 0.96 | 0.96 |
  | `sds`, reranked, table reader | 0.77 | 1.00 | 1.00 | 0.95 | 0.96 |
  | `dms`, hybrid | 0.47 | 0.73 | 0.84 | 0.62 | 0.65 |
  | `dms`, hybrid, table reader | 0.47 | 0.73 | 0.84 | 0.62 | 0.65 |
  | `dms`, reranked | 0.69 | 0.90 | 0.96 | 0.85 | 0.86 |
  | `dms`, reranked, table reader | 0.69 | 0.90 | 0.96 | 0.85 | 0.86 |
  | `wb-local`, hybrid | 0.52 | 0.73 | 0.77 | 0.65 | 0.67 |
  | `wb-local`, hybrid, table reader | 0.55 | 0.80 | 0.83 | 0.70 | 0.72 |
  | `wb-local`, reranked | 0.75 | 0.88 | 0.88 | 0.83 | 0.84 |
  | `wb-local`, reranked, table reader | 0.81 | 0.94 | 0.94 | 0.89 | 0.90 |

  The synthetic tables are clean, and TableFormer already reads them; on the
  private set, reranked, `table` R@10 goes 0.75 → 1.00 (R@1 0.50 → 0.75) and
  `exact_id` 0.50 → 1.00, every other type unchanged; German questions R@10
  0.88 → 0.96, English unchanged. Two private questions stay incomplete with
  reranking (the `160‘000` glyph, see the PDF backend below, and one more),
  against four before. Against Lancy 0.x with Gemma reranking on `wb-local`
  (R@10 0.83, nDCG@10 0.82) the new stack is now above on every metric.
  Without words from the text layer, the VLM's own spelling cost hybrid R@1 on
  both synthetic sets (`sds` 0.69 → 0.67, `dms` 0.47 → 0.44): words joined at
  a line wrap in 58 of 1,544 DMS table words, and "gemäss" written as "gemäß".
- Ingest time of the table reader (requests in parallel per page batch, on the
  Spark next to Gemma): `sds` 18 tables, median 0.7 s per table, 13 s added;
  `dms` 45 tables, 0.7 s, 25 s added; `wb-local` 1,920 tables in 539 files,
  median 1.5 s, max 60 s, 54 min added to the ingest. 48 private tables (2.5 %)
  keep TableFormer's cells, where the model loops until its output limit; by
  their output tokens (about 210,000) an estimated third of the added time
  (see BACKLOG.md).
- Character clean-up (NFC, control characters removed) on `wb-local`: 80 of
  539 files changed (84 text items to NFC, 2,098 control characters); hybrid
  R@1 0.52 → 0.58, MRR 0.65 → 0.69, nDCG@10 0.67 → 0.70, mostly `table` and
  `single_hop`; reranked unchanged. `sds` and `dms` contain none of these
  characters. 1,733 U+FFFD and 1,073 private-use glyphs remain, counted per
  document in the ingest report.
- PDF backend pypdfium2 against docling-parse (default), hybrid and reranked:
  `dms` equal on every metric; `sds` equal except reranked R@5 1.00 → 0.94 (one
  question). pypdfium2 keeps en dashes and reads `‘` right, but splits some
  words ("v erursachen") and dropped one heading line. On `wb-local` (both
  with the character clean-up):

  | Run | R@1 | R@5 | R@10 | MRR | nDCG@10 |
  |---|---|---|---|---|---|
  | hybrid, docling-parse | 0.58 | 0.73 | 0.77 | 0.69 | 0.70 |
  | hybrid, pypdfium2 | 0.61 | 0.77 | 0.83 | 0.73 | 0.75 |
  | reranked, docling-parse | 0.75 | 0.88 | 0.88 | 0.83 | 0.84 |
  | reranked, pypdfium2 | 0.78 | 0.94 | 0.94 | 0.88 | 0.89 |

  The `160‘000` question (wb-018) is found; U+FFFD in the parsed private
  corpus drops from 1,733 to 33, so docling-parse leaves many glyphs
  undecoded. pypdfium2 gives 10 % more chunks (31,013 against 28,246).
- Answers (`POST /api/v1/answer`: reranked top 10, Gemma 4 26B, prompt
  `cfc180ca2cca`), scored with `score_answers.py`; `wb-local` on the KB with
  the table reader:

  | Corpus | n | Abstain | Answered | Complete | Shown R | Cited R | Quote | Cit. doc |
  |---|---|---|---|---|---|---|---|---|
  | `sds` | 18 | 1.00 | 1.00 | 1.00 | 1.00 | 0.94 | 1.00 | 0.97 |
  | `dms` | 48 | 1.00 | 0.95 | 0.91 | 0.96 | 0.80 | 0.90 | 0.93 |
  | `wb-local` | 34 | 0.50 | 1.00 | 1.00 | 0.94 | 0.91 | 0.97 | 0.94 |

  Generation took a median of about 4 s per answer, measured while an ingest
  shared the Spark's GPU. Every must-abstain question abstains except one
  private question, answered from a filled-in exercise sheet. On `dms` the
  weak types are `table` (half of the quotes not found: the model joins cells
  from different columns into one quote), `multi_hop` (Cited R 0.67) and the
  must-abstain questions with evidence, which abstain without citing what the
  documents do say (a planned but not yet done test). Under the JSON schema
  Gemma is sensitive to added prompt rules: rules that target these types
  can make it answer "which products" questions with one product, or with no
  claim, while it reports the status "answered". Its status is therefore no
  measure of completeness, and prompt changes wait for labels that measure
  answer correctness.
- Baselines on the 150-question set (KB `dms2`, current defaults: min-max
  hybrid, Qwen3-Reranker-4B over 50 candidates; answers with prompt
  `cfc180ca2cca`). Retrieval, reranked, by type:

  | Type | n | R@1 | R@5 | R@10 | Full@10 | MRR | nDCG@10 |
  |---|---|---|---|---|---|---|---|
  | single_hop | 30 | 0.87 | 1.00 | 1.00 | 1.00 | 0.93 | 0.95 |
  | table | 22 | 0.82 | 0.91 | 0.91 | 0.91 | 0.86 | 0.88 |
  | exact_id | 15 | 0.73 | 0.93 | 1.00 | 1.00 | 0.82 | 0.86 |
  | multi_hop | 15 | 0.46 | 0.71 | 0.84 | 0.73 | 0.82 | 0.74 |
  | cross_lingual | 15 | 0.60 | 0.87 | 1.00 | 1.00 | 0.70 | 0.77 |
  | aggregation | 12 | 0.58 | 0.94 | 1.00 | 1.00 | 0.86 | 0.92 |
  | conflict | 11 | 0.50 | 0.95 | 1.00 | 1.00 | 0.91 | 0.92 |
  | attribution | 8 | 0.75 | 1.00 | 1.00 | 1.00 | 0.84 | 0.88 |
  | metadata | 7 | 0.79 | 1.00 | 1.00 | 1.00 | 0.93 | 0.94 |
  | unanswerable (with evidence) | 8 | 0.38 | 0.62 | 0.88 | 0.88 | 0.52 | 0.59 |
  | **all** | 143 | 0.68 | 0.91 | 0.96 | 0.95 | 0.84 | 0.86 |

  Hybrid only: R@1 0.39, R@5 0.74, R@10 0.84, MRR 0.57, nDCG@10 0.63;
  weakest `cross_lingual` (R@10 0.53) and `multi_hop` (0.69). By language,
  reranked R@1 is lowest for Italian questions (0.46; German 0.71, English
  0.72, French 0.67). Incomplete at k=10 after reranking: `dms-012`,
  `-021`, `-023` (known), `dms-079` (the scanned certificate again), and
  `dms-097`, `-103`, `-148`, where one of two or three groups is not
  retrieved.

  Answers, by type:

  | Type | n | Abstain | Answered | Facts | Correct | Shown R | Cited R | Quote |
  |---|---|---|---|---|---|---|---|---|
  | single_hop | 30 | — | 0.97 | 0.95 | 0.93 | 1.00 | 0.93 | 0.97 |
  | table | 22 | — | 1.00 | 0.93 | 0.91 | 0.91 | 0.91 | 0.80 |
  | exact_id | 15 | — | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 0.98 |
  | multi_hop | 15 | — | 0.80 | 0.70 | 0.67 | 0.84 | 0.63 | 0.96 |
  | cross_lingual | 15 | — | 0.87 | 0.83 | 0.80 | 1.00 | 0.87 | 1.00 |
  | aggregation | 12 | — | 1.00 | 0.86 | 0.83 | 1.00 | 0.90 | 0.93 |
  | conflict | 11 | — | 1.00 | 0.82 | 0.82 | 1.00 | 0.68 | 0.89 |
  | attribution | 8 | — | 1.00 | 0.94 | 0.88 | 1.00 | 1.00 | 1.00 |
  | metadata | 7 | — | 0.86 | 0.79 | 0.71 | 1.00 | 0.79 | 1.00 |
  | unanswerable | 15 | 0.93 | — | — | — | 0.88 | 0.12 | 1.00 |
  | **all** | 150 | 0.93 | 0.95 | 0.88 | 0.86 | 0.96 | 0.83 | 0.94 |

  The model often answers English and Italian questions in German, so key
  facts carry alternatives in several languages. Of the 19 answers with a key
  fact missing, 7 abstain: 5 with all evidence shown (`dms-032`, `-043`,
  `-064`, `-105`, `-120`), 2 with part of it (`dms-021`, `-103`). The rest
  leave out half of a two-part question (a date, the superseded value's
  replacement, a second complaint) or, once, report a wrong value (`dms-079`:
  the tensile strength as yield strength).

  Runs: `runs/next-dms2-base-minmax.json`, `next-dms2-base-minmax-rerank.json`,
  `answers-dms2.json`.
- Effect of the corpus extension on the first 48 questions (46 with
  evidence), `dms` against `dms2`. The `dms` runs were repeated on the day of
  the `dms2` runs and match the stored baselines (hybrid R@1 0.47 → 0.46, one
  tie; everything else equal), so the differences come from the corpus:

  | Run, first 48 | R@1 | R@5 | R@10 | Full@10 | MRR | nDCG@10 |
  |---|---|---|---|---|---|---|
  | hybrid, `dms` | 0.47 | 0.73 | 0.84 | 0.80 | 0.62 | 0.65 |
  | hybrid, `dms2` | 0.40 | 0.71 | 0.84 | 0.80 | 0.57 | 0.62 |
  | reranked, `dms` | 0.69 | 0.90 | 0.96 | 0.93 | 0.85 | 0.86 |
  | reranked, `dms2` | 0.69 | 0.89 | 0.95 | 0.93 | 0.83 | 0.84 |

  Reranked, one question is lost: `dms-023` (Montbrun firmware) falls out of
  the top 20 behind the FMEA and the new 8D report on the belt; `dms-027` and
  `dms-030` improve, because the register gained a row and is chunked
  differently. Hybrid R@1 loses three questions to new distractors or that
  re-chunking: `dms-006` (the gauge list ranks first), `dms-019` (the
  register row moves to rank 10) and `dms-027` (the register snapshot of
  30.06.2026 ranks first). Recall at 10 is unchanged.

  Answers on the first 48 vary from run to run more than the corpus moves
  them: two runs on `dms` with the same prompt score Correct 0.81 and 0.79
  and miss different questions; `dms2` scores 0.86. Abstain drops from 1.00
  to 0.80 (`dms-046`: the model states that the cause is suspected, not
  confirmed, but with status partial; its sources are documents of the first
  corpus). Answer comparisons therefore need repeated runs.
- Answer language (`dms2`, 150 questions, three runs per setting; the runs
  of a setting differ by at most 0.02). The question's language is detected
  with py3langid (right for all 202 golden questions) and named in the user
  message, "Answer in English.", after the question:

  | Setting | Lang | Correct | Abstain | Cited R |
  |---|---|---|---|---|
  | language not named | 0.52 | 0.84–0.86 | 0.93 | 0.82–0.83 |
  | language named after the question | 0.99 | 0.79 | 0.93 | 0.80 |

  Without it, English questions got German answers in every case and French
  ones in three of four. With it, answers lose parts of two-part questions
  (the second complaint, a date, a hardness value), also for German questions
  (Correct 0.86 → 0.78), while Italian ones gain (0.64 → 0.79). Named inside
  the question line instead, Correct falls to 0.76 and Abstain to 0.87.
  Runs: `runs/answers-dms2-base-r*.json`, `-lang-r*`, `-langq-r*`.
- Answer language, written freely and the claim texts translated in a second
  call when they are not in the question's language (quotes and citations
  unchanged), against the language named (`dms2-all`, 150 questions, three
  runs each, recorded side by side; every run of a variant scores the same):

  | Variant | Correct | Lang | de / en / fr / it Correct | Generate median, p95 |
  |---|---|---|---|---|
  | language named | 0.79 | 0.98 | 0.80–0.82 / 0.80 / 0.75–0.81 / 0.71 | 2.8 s, 9.0 s |
  | translated | 0.81 | 0.99 | 0.80 / 0.86 / 0.88 / 0.64 | 3.4 s, 9.3 s |

  66 of 150 answers were translated (median 1.1 s). German questions are
  never translated, and score the same both ways: with the current corpus
  and parser defaults, naming the language no longer costs German answers
  (the earlier 0.86 → 0.78). The variants trade questions, 6 one way and 9
  the other, five of them German, where only "Answer in German." differs:
  much of the difference is the prompt's wording, not the language. The
  translation dropped a value once (`dms-066`: "2,4 mm/s" missing from the
  French claim), which the quote check cannot see; it also left a German
  date in an English claim ("3. März 2025"). The language stays named. Runs:
  `runs/answers-dms2-named-r*.json`, `-translated-r*`.
- Combined parser setting: pypdfium2 + table reader + character clean-up,
  against the current defaults (docling-parse, TableFormer; the private
  rows with clean-up):

  | Corpus, run | R@1 | R@5 | R@10 | MRR | nDCG@10 |
  |---|---|---|---|---|---|
  | `sds`, hybrid, defaults | 0.69 | 0.88 | 0.94 | 0.85 | 0.87 |
  | `sds`, hybrid, combined | 0.67 | 0.88 | 0.94 | 0.82 | 0.86 |
  | `sds`, reranked, defaults | 0.77 | 1.00 | 1.00 | 0.96 | 0.96 |
  | `sds`, reranked, combined | 0.77 | 0.94 | 1.00 | 0.95 | 0.95 |
  | `dms2`, hybrid, defaults | 0.39 | 0.74 | 0.84 | 0.56 | 0.63 |
  | `dms2`, hybrid, combined | 0.38 | 0.74 | 0.84 | 0.56 | 0.62 |
  | `dms2`, reranked, defaults | 0.68 | 0.91 | 0.96 | 0.84 | 0.86 |
  | `dms2`, reranked, combined | 0.68 | 0.91 | 0.96 | 0.83 | 0.86 |
  | `wb-local`, hybrid, clean-up | 0.58 | 0.73 | 0.77 | 0.69 | 0.70 |
  | `wb-local`, hybrid, combined | 0.61 | 0.80 | 0.86 | 0.75 | 0.77 |
  | `wb-local`, reranked, clean-up | 0.75 | 0.88 | 0.88 | 0.83 | 0.84 |
  | `wb-local`, reranked, table reader only | 0.81 | 0.94 | 0.94 | 0.89 | 0.90 |
  | `wb-local`, reranked, pypdfium2 only | 0.78 | 0.94 | 0.94 | 0.88 | 0.89 |
  | `wb-local`, reranked, combined | 0.78 | 0.97 | 0.97 | 0.89 | 0.91 |

  On the private set one question stays incomplete at k=10 (four with the
  defaults). The `sds` loss at R@5 is the question pypdfium2 alone loses. The
  table reader with pypdfium2 takes its reference words from text lines,
  since that backend has no word cells. Private ingest with the combination:
  1,987 tables, median 1.8 s per table (one at 145 s), 80 min added, 54 kept
  TableFormer's cells, 6,347 words taken from the text layer; U+FFFD 31.
- KB filter as a list of readable KBs (`terms` instead of `term`), logged in
  as an eval account, reranked min-max, side by side with the earlier probe:
  `dms2` and `sds` scores identical on every metric and question type (`dms2`
  R@1 0.68, R@5 0.91, R@10 0.96, nDCG@10 0.86). 148 of 150 `dms2` passage
  lists identical; in the other two, neighbouring passages trade ranks 5 and
  6. Runs: `runs/next-*-authbefore-rerank.json`, `-authafter-`.
- Superseded sources in answers, on the 11 `conflict` questions of `dms`,
  three runs per variant. KB `dms-intake` is the DMS corpus pushed through
  the intake (`push_dms.py`: DMS number and revision from the manifest; 72
  versions, 67 current); `run_answers.py --manifest` maps its paths back to
  corpus paths. Key facts count only claims that cite a current version.

  | Variant | Correct | Shown R | Cited R | Quote |
  |---|---|---|---|---|
  | `dms2-all` (corpus ingest, no revision data) | 0.82 | 1.00 | 0.73–0.77 | 0.97–1.00 |
  | `dms-intake`, superseded left out (default) | 0.73 | 0.86 | 0.64 | 0.99–1.00 |
  | `dms-intake`, superseded included, not marked | 0.82 | 1.00 | 0.77 | 0.97 |
  | `dms-intake`, superseded included and marked | 0.91 | 1.00 | 0.82–0.86 | 0.95 |

  Every run of a variant fails the same questions. Marked, every claim that
  cites a superseded source says so in the question's language ("überholte
  Revision B", "superata", "version obsolète"), in 6–8 answers per run;
  unmarked, three claims give the old value by its revision ("In der
  Revision A …") and none calls it superseded. Marked, `dms-129` also names
  the replacement part (3502-2211); its sources are current, the note's
  "answer from the other sources" changes how the model reads them. Left out,
  `dms-124` loses its key fact "Rev. B": the answer is right ("required") but
  has no earlier revision to set it apart from. `dms-128` fails in every
  variant (closed, without the date). The lower Quote marked: table rows the
  model rebuilt in `dms-125`. Runs: `runs/answers-conflict-*-r*.json`.
- Stricter reranker instruction ("states the specific information the
  question asks for (a value, date, name, reason, confirmation or step), not
  only the same products, customers or documents the question names"),
  against the domain instruction, reranked min-max, side by side:

  | Corpus, instruction | R@1 | R@5 | R@10 | MRR | nDCG@10 |
  |---|---|---|---|---|---|
  | `dms2`, domain | 0.68 | 0.91 | 0.97 | 0.84 | 0.86 |
  | `dms2`, stricter | 0.68 | 0.92 | 0.97 | 0.84 | 0.86 |
  | `sds`, domain | 0.77 | 0.94 | 1.00 | 0.95 | 0.95 |
  | `sds`, stricter | 0.77 | 1.00 | 1.00 | 0.97 | 0.97 |
  | private, domain | 0.78 | 0.97 | 0.97 | 0.89 | 0.91 |
  | private, stricter | 0.81 | 0.96 | 0.97 | 0.90 | 0.92 |

  It does not close the `dms2` gap at rank 1: 27 questions change their
  first evidence rank, 6 gain rank 1 and 6 lose it. Of the 7 ranking-trap
  questions, 3 are at rank 1 with either instruction (`dms-051`, `-066`,
  `-101`), `dms-116` moves 7 → 5, `dms-120` 4 → 2, two stay at 2. On
  answers it costs `dms2` Correct 0.79 → 0.76 (see the agent loop below), so
  the domain instruction stays. Runs: `runs/next-*-instr0-rerank.json`,
  `-instr1-`.
- Agent loop (`lancy.agent`) against the plain answer, `dms2-all`, 150
  questions, three runs each, side by side with the stricter reranker
  instruction; "named" is the plain answer with the earlier domain
  instruction, recorded the same day before the reranker change:

  | Type | n | named | plain | agent | agent searches per question |
  |---|---|---|---|---|---|
  | aggregation | 12 | 0.75 | 0.67 | 0.67 | 1.1 |
  | attribution | 8 | 0.88 | 0.88 | 0.88 | 0.2 |
  | conflict | 11 | 0.82 | 0.82 | 0.82 | 0.5 |
  | cross_lingual | 15 | 0.73 | 0.80 | 0.87 | 0.5 |
  | exact_id | 15 | 0.80 | 0.80 | 0.80 | 0.1 |
  | metadata | 7 | 0.43 | 0.43 | 0.43 | 0.0 |
  | multi_hop | 15 | 0.60 | 0.33 | 0.60 | 1.3 |
  | single_hop | 30 | 0.90 | 0.90 | 0.87 | 0.3 |
  | table | 22 | 0.91 | 0.91 | 0.91 | 0.4 |
  | unanswerable (Abstain) | 15 | 0.93 | 1.00 | 1.00 | 1.7 |
  | **all** (Correct) | 150 | 0.79 | 0.76 | 0.79 | |

  The agent searched in 36 of 150 questions; per answer the median latency
  goes from 4.3 s to 6.8 s, p95 from 10.7 s to 19.1 s. Shown R 0.97 → 0.98,
  Cited R 0.80 → 0.82. On `multi_hop` alone (15 questions, earlier the same
  evening) the agent's searches complete the evidence of `dms-023`, `-097`,
  `-103` (Shown R 0.88 → 0.97). The stricter reranker instruction, neutral
  in the retrieval scores, costs answers: Correct 0.79 → 0.76, `multi_hop`
  0.60 → 0.33, `aggregation` 0.75 → 0.67 (`cross_lingual` 0.73 → 0.80
  gains): it changes what else fills the top 10, which the evidence ranks do
  not show. Three runs of the same sequence score the same, but the
  `multi_hop` questions run on their own scored plain 0.47 against 0.33 in
  the full run: the spread between runs is about two questions per type, more
  than the identical repeats suggest. The first agent version, which let
  Gemma end a turn with text, searched in 1 of 15 `multi_hop` questions: it
  answered instead. Runs: `runs/answers-dms2-plain-r*.json`, `-agent-r*`,
  `runs/answers-multihop-*`.
- Agent loop on the domain reranker instruction (the instruction kept),
  against the plain answer with the same instruction ("named" above), three
  runs each:

  | Type | n | plain | agent |
  |---|---|---|---|
  | aggregation | 12 | 0.75 | 0.75 |
  | attribution | 8 | 0.88 | 0.88 |
  | conflict | 11 | 0.82 | 0.82 |
  | cross_lingual | 15 | 0.78 | 0.73 |
  | exact_id | 15 | 0.80 | 0.80 |
  | metadata | 7 | 0.43 | 0.29 |
  | multi_hop | 15 | 0.60 | 0.56 |
  | single_hop | 30 | 0.88 | 0.90 |
  | table | 22 | 0.91 | 0.91 |
  | unanswerable (Abstain) | 15 | 0.93 | 1.00 |
  | **all** (Correct) | 150 | 0.79 | 0.78–0.79 |

  No gain: the agent's earlier 0.76 → 0.79 recovered what the stricter
  instruction lost. It searched in 32 of 150 questions; 19 runs ended at
  the step limit instead of calling `done`; tokens per answer median 2,842
  → 6,310. The agent stays an option of the request, off by default. Runs:
  `runs/answers-dms2-agentdomain-r*.json`.
- Agent loop with the evidence pool ordered by each passage's best
  reranker score against the question or any part the agent named, against
  the agent loop alone, three runs each: Correct 0.78–0.79 both; per type
  `multi_hop` 0.56 → 0.40, `attribution` 0.88 → 0.75, `unanswerable`
  (Abstain) 1.00 → 0.93, `aggregation` 0.75 → 0.81, `exact_id` 0.80 →
  0.87, `table` 0.91 → 0.95, `cross_lingual` 0.73 → 0.80. No gain overall
  and a loss on the type it was meant for; not kept. Runs:
  `runs/answers-dms2-agentparts-r*.json`.
- Reranker instruction sent by Lancy in the query (`RERANK_INSTRUCTION`)
  instead of fixed in the vLLM template, same text: reranked `dms2` and
  `sds` score the same on every metric; 149 of 150 `dms2` passage lists
  and all 18 `sds` lists are identical (`dms-088` swaps two near-tied
  passages at rank 5). Runs: `runs/next-*-instrquery-rerank.json`.
- Why `dms2` answers fail (plain answer, domain reranker instruction; the
  29 answerable questions wrong in at least two of three runs). In 25 the
  model was shown every evidence group; 4 miss evidence (`dms-021`, `-023`,
  `-097`, `-103`). The 25 by cause:

  | Cause | n | Questions |
  |---|---|---|
  | a part of a multi-part question left out ("who signed, and when": the name only; "which customers": one of three) | 9 | `dms-019`, `-042`, `-067`, `-073`, `-109`, `-110`, `-135`, `-136`, `-138` |
  | a key fact asks for more than the question ("is it closed?" fails without the date) | 6 | `dms-017`, `-028`, `-069`, `-089`, `-128`, `-129` |
  | abstains with the evidence shown ("the French bakery" not linked to the customer's name; "the current software" without knowing which version is current) | 5 | `dms-032`, `-043`, `-064`, `-105`, `-120` |
  | the scorer misses a right answer ("the A value is 2" against "A 2"; "suspected, not confirmed" with status partial) | 3 | `dms-015`, `-056`, `-046` |
  | other (the manufacturer's own name not recognised; the hours instead of the reason) | 2 | `dms-098`, `-116` |

  Retrieval is not where answers fail (Shown R 0.97); reading is.
- Fuller answers with layout (plain answer, `dms2`, one run each, side by
  side on the same index): the prompt asks for the direct answer, then the
  details the asker will want next and every matching case, without labels
  or padding; each claim carries a `layout` (`sentence`, `paragraph`,
  `bullet`, `step`) and `**bold**` for the value asked for. Before: the
  prompt asked for "one short statement" per claim, and answers had a median
  of 1 claim.

  | Type | n | before | after |
  |---|---|---|---|
  | aggregation | 12 | 0.75 | 0.92 |
  | attribution | 8 | 0.88 | 0.88 |
  | conflict | 11 | 0.82 | 1.00 |
  | cross_lingual | 15 | 0.73 | 0.80 |
  | exact_id | 15 | 0.80 | 1.00 |
  | metadata | 7 | 0.43 | 0.86 |
  | multi_hop | 15 | 0.60 | 0.73 |
  | single_hop | 30 | 0.90 | 1.00 |
  | table | 22 | 0.91 | 0.95 |
  | unanswerable (Abstain) | 15 | 0.93 | 0.93 |
  | **all** (Correct) | 135 | 0.79 | 0.92 |

  Claims 228 → 399 (median 1 → 2 per answer), generation median 2.8 s →
  4.6 s, max 35 s. Most of the gain is the left-out part of multi-part
  questions and key facts beyond the question's letter (the two largest
  causes above): a fuller answer states them. Quote 0.92–1.00 per type
  against 0.88–1.00, and citations to the evidence's own document lower on
  `conflict` (0.90 → 0.71). Two answers reported "answered" with no claims;
  the schema now requires a claim unless the status is
  `insufficient_evidence` (checked on those two, not on a full run). One run
  per variant, so a type moves by about two questions between runs; the
  overall gain is far beyond that. Prompt versions `9e959c174357` →
  `4d807d57028d`. Runs: `runs/answers-dms2-beforelayout-r1.json`,
  `runs/answers-dms2-fuller-r1.json`.
- Fuller answers, claim text stated in full: the model had moved the facts
  of a list into the quotes and left the claim text as a lead-in ("The
  machines she worked on were:"; 44 claims ending with a colon). The prompt
  now says the text states the fact itself, the quote only proves it, and an
  enumeration is one bullet claim per item. One run: Correct 0.91 against
  0.92 (123 against 124 of 135; `multi_hop` 0.73 → 0.67, `attribution` 0.88
  → 1.00, within the run-to-run spread), Abstain 0.93 unchanged, claims
  ending with a colon 44 → 15, no answer without claims (with the schema
  requiring one). Generation median 4.6 s → 6.0 s. Prompt version `1b13f0564a1f`.
  Runs: `runs/answers-dms2-fullertext-r1.json`, `-r2`, `-r3`; the three
  score the same on every type (Correct 0.91, Abstain 0.93), as earlier
  repeats of one prompt did.
- Fuller answers on SDS and the private set, against the short prompt, one
  run each, side by side (two API instances on copies of the app database;
  the short prompt from commit `f20d480`). Neither set has key facts yet, so
  Correct is not scored. SDS (18): abstention, recall and language
  unchanged; Quote 1.00 → 0.95 (one `aggregation` answer). Private (34):
  Abstain 0.50 both (the one must-abstain question answered from a
  filled-in exercise sheet, see BACKLOG), Cited R 0.94 both, Quote 0.97 →
  0.94, citations into an evidence document 0.96 → 0.87 (`cross_lingual`
  0.87 → 0.62): the fuller answers cite more documents around the evidence.
  Generation median 3.3 s → 8.9 s (SDS), 4.2 s → 10.0 s (private). Runs:
  `runs/answers-sds-before-r1.json`, `runs/answers-sds-fuller-r1.json`; the
  private runs in the private folder.
- Restricted questions (`check_access.py`): the 135 answerable `dms2`
  questions asked by an account that reads `sds` only, and the 16 answerable
  `sds` questions by an account without any KB. No leak in any question type:
  every probe and answer request refused as an unknown KB (404), and no
  passage of a question's evidence documents in the `sds` search.
- Why `dms2` answers fail on the current prompt (`1b13f0564a1f`, plain
  answer, the three `fullertext` runs; the 12 answerable questions wrong in
  at least two of three runs, each wrong in all three):

  | Cause | n | Questions |
  |---|---|---|
  | abstains with every evidence group shown | 5 | `dms-032`, `-043`, `-064`, `-105`, `-120` |
  | evidence not shown (Shown R 0.5–0.67) | 4 | `dms-021`, `-023`, `-097`, `-103` |
  | the wrong row of a table chosen for one part | 1 | `dms-109` |
  | a detail left out ("the wrong sign" as "an error") | 1 | `dms-035` |
  | the scorer misses a right answer | 1 | `dms-015` |

  Of the 9 multi-part questions answered in part before the fuller answers,
  8 are correct in every run; no failure is a left-out part.
- Metadata filters per KB (`lancy.filters`), reranked min-max, side by side,
  no filter set: before; after the corpus KBs got their metadata
  (`lancy.metadata`: the manifests' fields and `detected_language` written
  onto indexed chunks of `dms2-all` and `sds-all`, `detected_language` on
  `dms-intake`); after the filter code.

  | Corpus | R@1 | R@5 | R@10 | MRR | nDCG@10 | top-10 lists identical |
  |---|---|---|---|---|---|---|
  | `dms2`, before | 0.68 | 0.91 | 0.96 | 0.83 | 0.86 | |
  | `dms2`, metadata written | 0.68 | 0.91 | 0.97 | 0.84 | 0.86 | 140 of 150 |
  | `dms2`, filter code | 0.68 | 0.91 | 0.97 | 0.84 | 0.86 | 150 of 150 |
  | `sds`, all three | 0.77 | 0.94 | 1.00 | 0.95 | 0.95 | 17, then 18 of 18 |
  | private, all three | 0.78 | 0.97 | 0.97 | 0.89 | 0.91 | 34 of 34 |

  The code without a filter changes nothing. Writing the metadata moved
  passages below the evidence in 10 `dms2` lists and one `multi_hop`
  question's evidence into the top 10: `update_by_query` rewrites every
  chunk of the KB, and until segments merge the deleted copies count in the
  index-wide BM25 statistics (see BACKLOG, Retrieval). Every other type
  scores the same. The detected language agrees with the manifest's on all
  72 DMS documents and all 20 SDS sheets. Runs:
  `runs/next-*-filtbefore-rerank.json`, `-filtbackfill-`, `-filtafter-`.
- Batch analysis on `golden/batch.yaml` (97 labels: five 8D reports, ten
  SDS sheets; one question no sheet answers, so null is its only right
  answer), three runs per prompt, side by side:

  | Prompt | Correct | Null right | Missed | Quote |
  |---|---|---|---|---|
  | `analysis-2` | 0.93–0.94 | 1.00 | 0.08–0.09 | 1.00 |
  | `analysis-3`: yes or no wherever the document settles it, in any words | 0.96–0.97 | 1.00 | 0.04–0.05 | 1.00 |

  Every wrong answer is a yes-or-no question answered null. `analysis-2`
  answers null where the document answers in its own terms: a cause stated
  as the root cause, a sheet with a UN number and transport class asked
  whether the product is dangerous goods. `analysis-3` answers all 8D
  questions and 1–2 more of the 5 dangerous-goods sheets, and never says yes
  where no sheet states it (biodegradable). Choices, numbers and texts are
  right in every run; quotes found in every answer. Per document median
  16 s with the GPU shared. Runs: `runs/batch-base-r*.json`,
  `runs/batch-yesno-r*.json`.
- Query instruction for the embedder (`EMBED_QUERY_PREFIX`, Qwen3's
  `Instruct: … Query:` on queries, nothing on documents) against none, side
  by side:

  | Corpus, run | R@1 | R@10 | nDCG@10 |
  |---|---|---|---|
  | `dms2` hybrid, with / without | 0.40 / 0.41 | 0.84 / 0.85 | 0.64 / 0.65 |
  | `sds` hybrid | 0.67 / 0.73 | 0.94 / 0.91 | 0.86 / 0.88 |
  | private hybrid | 0.61 / 0.52 | 0.86 / 0.83 | 0.76 / 0.71 |
  | all three reranked | the same | the same | the same |

  The reranker evens it out (43 of 150 `dms2` top-10 lists change order, no
  metric does). Without it the instruction is clearly ahead on the private
  set and within a question on the others; it stays. Runs:
  `runs/next-*-prefix*.json`, `-noprefix*`.
- Document metadata in the source blocks (type, the DMS's status, revision,
  release date as attributes of each `<source>`, and a system prompt
  sentence to use them for the current or newest document; prompt
  `e4be37c1a94d`) against the current prompt (`1b13f0564a1f`), `dms2-all`
  with the manifest's metadata, three runs each, side by side (two API
  instances on copies of the app database):

  | Variant | Correct | Abstain | Answered | Cited R |
  |---|---|---|---|---|
  | current prompt | 0.91–0.93 | 0.93 | 0.96 | 0.86 |
  | metadata in sources | 0.93–0.95 | 0.80–0.87 | 0.98–0.99 | 0.87–0.90 |

  Right in all three runs with the metadata and in none without:
  `dms-105`, `-120` (two of the five abstentions with every evidence group
  shown); right more often: `dms-035`, `-097`, `-109`. `dms-064` ("the
  current KD 40 software"), the change's main target, fails either way.
  Lost: the must-abstain `dms-147` (3 of 3) and `dms-148` (2 of 3), both
  with a false premise; the variant states the right facts and corrects
  the premise, but reports "answered" where the prompt asks for
  "insufficient_evidence"; and `dms-119` in 2 of 3. Kept: more questions
  right, and the two lost ones state what is true. Runs:
  `runs/answers-dms2-srcbase-r*.json`, `-srcmeta-r*`.
- The LLM: Qwen4-35B-A3B (NVFP4 on vLLM, thinking on, `ANSWER_MAX_TOKENS`
  16384) against Gemma 4 26B, with everything else equal: `dms2-all`, the
  agent off, prompt `e4be37c1a94d` (metadata in sources), three runs each,
  the Gemma runs being the `srcmeta` runs above:

  | LLM | Correct | Abstain | Answered | Cited R | Quote | Cit. doc | Generate (median) |
  |---|---|---|---|---|---|---|---|
  | Gemma 4 26B | 0.93–0.95 | 0.80–0.87 | 0.98–0.99 | 0.87–0.90 | 0.91–0.93 | 0.91–0.92 | 5.3–9.0 s |
  | Qwen4-35B-A3B | 0.99 | 0.80–1.00 | 0.99 | 0.96–0.97 | 0.99 | 0.76–0.77 | 26.2–26.8 s |

  By type, Qwen4 against Gemma:

  | Type | Metric | Gemma | Qwen4 |
  |---|---|---|---|
  | `multi_hop` | Correct / Cited R / Quote | 0.73–0.80 / 0.77–0.80 / 0.88–0.95 | 0.87 / 0.88 / 1.00 |
  | `table` | Quote | 0.76–0.80 | 1.00 |
  | `cross_lingual` | Correct | 0.87 | 1.00 |
  | `single_hop` | Correct | 0.90–0.97 | 1.00 |
  | `conflict` | Cited R | 0.77–0.82 | 0.95–1.00 |
  | `metadata` | Cited R | 0.64–0.86 | 1.00 |
  | `unanswerable` | Cited R | 0.25 | 0.88 |

  Qwen4 quotes table rows as they stand (Gemma joined cells from different
  columns into one quote), and on must-abstain questions with evidence it
  abstains and cites what the documents do say, which Gemma did not. Two runs
  abstain on every must-abstain question; the third answers three of them
  (`dms-046` and the false-premise `dms-147` and `dms-148`, which Gemma
  answers too), so its floor equals Gemma's. Cit. doc is lower on every type
  (0.63–0.82 against 0.77–0.98): Qwen4 writes about six claims per answer
  against two, the extra ones citing related documents of the same case (the
  service report beside the 8D report, the complaint email beside the
  complaint register). Its quotes are found in 99 % of citations, so these
  citations are grounded; Cit. doc counts only documents labelled as
  evidence. Missed in all six runs: `dms-021` and `dms-023` (key facts),
  `dms-043` (abstention). The cost is time: about 26.5 s per answer against
  5–9 s, from thinking and the longer answers.

  Batch analysis on `golden/batch.yaml`, three runs each:

  | LLM | Correct | Null right | Missed | Quote | Per document (median) |
  |---|---|---|---|---|---|
  | Gemma 4 26B (`analysis-3`) | 0.96–0.97 | 1.00 | 0.04–0.05 | 1.00 | 15.8–17.7 s |
  | Qwen4-35B-A3B | 1.00 | 1.00 | 0.00 | 1.00 | 8.6–8.8 s |

  Qwen4 answers the dangerous-goods question right on every sheet in every
  run, where Gemma answers null on three or four of them.

  Decided: Qwen4-35B-A3B is the LLM, its quality worth the longer answers.
  The agent loop is not measured with it yet: Qwen4 may return several tool
  calls in one turn, where the loop was built and measured on Gemma's one.
  Runs: `runs/answers-dms2-qwen4-r*.json`, `runs/batch-qwen4-r*.json`.
- **Docling 2.145 → 2.158** (docling-core 2.105 → 2.110, docling-parse
  7.24 → 7.29), parse settings unchanged (pypdfium2, table reader). Each
  corpus ingested twice with the same code, differing only in Docling (KBs
  `*-d145`, `*-d158`), `lancy-minmax`, with and without the reranker.
  `parser_check`: DMS 5 of 72 and SDS 3 of 20 documents chunk differently,
  in whitespace only (a space before a full stop gone from PDFs, a leading
  space after a line break in DOCX); the private set 456 of 573, about 28 %
  of its chunks changed with the characters in total equal (37.18 M), no new
  quality warnings and 4 gone.

  | Set | Path | R@1 | R@5 | R@10 | nDCG@10 |
  |---|---|---|---|---|---|
  | DMS (143) | reranked | 0.68 → 0.68 | 0.90 → 0.90 | 0.96 → 0.96 | 0.85 → 0.85 |
  | DMS | hybrid | 0.41 → 0.42 | 0.76 → 0.76 | 0.87 → 0.87 | 0.66 → 0.67 |
  | SDS (17) | reranked | 0.69 → 0.69 | 0.94 → 0.94 | 1.00 → 1.00 | 0.92 → 0.92 |
  | SDS | hybrid | 0.67 → 0.67 | 0.94 → 0.94 | 0.94 → 0.94 | 0.88 → 0.88 |
  | private (32) | reranked | 0.78 → 0.81 | 0.97 → 0.97 | 0.97 → 0.97 | 0.90 → 0.91 |
  | private | hybrid | 0.61 → 0.55 | 0.80 → 0.80 | 0.86 → 0.86 | 0.76 → 0.74 |

  By type, reranked: equal on DMS and SDS in every type; on the private set
  `cross_lingual` nDCG@10 0.63 → 0.70 and `multi_hop` 0.90 → 0.92, the rest
  equal. Recall equal on every set and path. Hybrid on the private set: two
  `single_hop` questions have their evidence at rank 2 instead of 1
  (nDCG@10 0.89 → 0.84); the reranker ranks them first again. Kept: the
  answering path (reranked) is equal or better on every set. Runs:
  `runs/next-{dms2,sds}-d{145,158}-*.json`; the private ones in the private
  folder.
- **vLLM 0.19 → 0.35** (embedder, reranker, table reader), **pypdfium2
  5.14 → 5.15** and **OpenSearch 3.9 → 3.10.1**, models and settings
  unchanged. `model_check` over the golden questions' keyword candidates:
  old and new vectors at cosine 0.9995 or above (mean 0.9999) on every set,
  the embedder's order of each question's chunks with the same top chunk
  everywhere; the reranker's top chunk the same for 146 of 150 DMS
  questions and all SDS and private ones, scores within 0.07 (0.006
  between two runs of one image). The old index stays valid with the new
  embedder. `parser_check` with the new table reader and pypdfium2: DMS and
  SDS chunk identically, the private set differs in 63 of 573 documents
  (all PDFs; 371 of their 19,602 chunks, characters 0.02 % fewer), no
  quality warning new or gone. Each corpus ingested again (KBs `*-v035`)
  and compared with the Docling 2.158 runs, `lancy-minmax`:

  | Set | Path | R@1 | R@5 | R@10 | nDCG@10 |
  |---|---|---|---|---|---|
  | DMS (143) | reranked | 0.68 → 0.68 | 0.90 → 0.90 | 0.96 → 0.96 | 0.85 → 0.85 |
  | DMS | hybrid | 0.42 → 0.41 | 0.76 → 0.76 | 0.87 → 0.87 | 0.67 → 0.66 |
  | SDS (17) | reranked | 0.69 → 0.69 | 0.94 → 0.94 | 1.00 → 1.00 | 0.92 → 0.92 |
  | SDS | hybrid | 0.67 → 0.67 | 0.94 → 0.94 | 0.94 → 0.94 | 0.88 → 0.88 |
  | private (32) | reranked | 0.81 → 0.78 | 0.97 → 0.97 | 0.97 → 0.97 | 0.91 → 0.90 |
  | private | hybrid | 0.55 → 0.55 | 0.80 → 0.80 | 0.86 → 0.89 | 0.74 → 0.75 |

  By type: each change is one question. DMS hybrid `cross_lingual` R@1
  0.20 → 0.13; private reranked one English `cross_lingual` question from
  rank 1 to 2, the same with the old index and the new reranker, so the
  reranker's doing, not the parse; private hybrid `cross_lingual` R@10
  0.40 → 0.60 and a `table` question from rank 1 to 2. Recall equal or
  better on every set and path. OpenSearch 3.10.1 over the same KBs: every
  ranking identical except two DMS hybrid questions with neighbours swapped
  below rank 3, metrics identical; its hybrid fusion mode, on by default,
  leaves pipeline-based hybrid queries as they were. Kept. Runs:
  `runs/next-{dms2,sds}-{v035q,v035,os310}-*.json` (`v035q`: old index,
  new model servers).
- **Follow-ups**, first run of `golden/dms-followups.yaml` on `dms2-all`
  with Qwen4 (prompt `e4be37c1a94d`; a follow-up always goes through the
  agent loop, which decides whether the previous turn's passages suffice):

  | Type | n | Correct | Abstain | Cited R | Quote | Cit. doc |
  |---|---|---|---|---|---|---|
  | `chain_start` | 7 | 1.00 | — | 0.93 | 1.00 | 0.68 |
  | `follow_up_reference` | 10 | 1.00 | — | 0.85 | 1.00 | 0.74 |
  | `follow_up_aspect` | 8 | 0.88 | — | 0.88 | 1.00 | 0.69 |
  | `topic_switch` | 1 | 1.00 | — | 1.00 | 1.00 | 0.80 |
  | `follow_up_unanswerable` | 2 | — | 1.00 | 0.50 | 1.00 | 0.30 |
  | all | 28 | 0.96 | 1.00 | 0.86 | 1.00 | 0.68 |

  References back ("that", "there", "it") resolve in every turn, and the
  topic switch leaves the earlier machine behind. The one miss, `dmsf-07-2`
  ("the blade's diameter on that occasion", after the September service at
  Valcerro): the agent's searches drop the occasion ("KS 350 blade diameter
  specification"), so the service report's measured 346 mm is not among the
  passages and the answer gives the nominal 350 mm, claiming the report
  records none. Generation median 33 s (p95 87 s). Run:
  `runs/answers-dmsf-qwen4-r1.json`.
- **Quotes repeated in a claim's text**: Qwen4 writes the citation into the
  claim, `[S2: "…"]` (2–4 % of its claims, none of Gemma's), or ends a claim
  with the cited text as a quotation of its own (both models). `clean_text`
  removes both, as it removes the other inline citations; a quotation inside
  a sentence or after a colon stays. Applied to the three `dms2-all` Qwen4
  runs and the follow-up run: 56–70 of about 935 claims per run change, every
  metric equal (key facts were never found only in the removed quotes).
- **Batch answers in the language of the questions** (prompt `analysis-4`):
  the user message names the questions' language, as the answer path does;
  the system prompt's rule alone did not hold against a document in another
  language (English questions over the five 8D reports: 3 of the 4 German
  reports answered in German before, none after). `golden/batch.yaml`, three
  runs each: Correct, Null right and Quote 1.00 with `analysis-3` and
  `analysis-4`, no misses; median per document 8.6–8.8 s against 9.6–9.7 s.
  Runs: `runs/batch-qwen4-lang-r*.json`.
- **Follow-up searches name the occasion**: the follow-up note of the
  agent's prompt asks for what a question refers to, "a thing, a case, or an
  occasion such as a service visit, a complaint or a measurement", with the
  conversation's identifiers (report or complaint number, customer, machine,
  date). `golden/dms-followups.yaml` on `dms2-all`: `dmsf-07-2` ("the blade's
  diameter on that occasion") right in 1 of 2 complete baseline runs and 3 of
  3 with the note, its searches naming the service report SR-2026-0449 in
  each; every other turn right in all five runs except one baseline
  abstention (`dmsf-01-4`). Generation median 27–34 s, as before. A third
  baseline run broke off: the answer to `dmsf-05-1` reached
  `ANSWER_MAX_TOKENS` (24576) with 1476 thinking tokens, a runaway reply
  (backlog). Runs: `runs/answers-dmsf-base-r3.json`,
  `runs/answers-dmsf-occasion-r*.json`.
- **Thinking level** (`LLM_REASONING_EFFORT`): Qwen4 at `low` against its
  default (`high`), prompt `e4be37c1a94d`, agent off for `dms.yaml`:

  | Set | Level | Correct | Abstain | Complete | Quote | Generate median / p95 | Completion tokens median |
  |---|---|---|---|---|---|---|---|
  | `dms.yaml` on `dms2-all`, 3 runs | default | 0.99 | 0.80–1.00 | 0.97 | 0.99 | 26.2–26.8 s / 74–77 s | 1410–1457 |
  | | low | 0.99 | 0.93–1.00 | 0.93–0.95 | 0.99 | 16.4–16.6 s / 46–49 s | 856–894 |
  | `dms-followups.yaml`, 3 runs | default | 1.00 | 1.00 | 1.00 | 0.99–1.00 | 27–34 s | 1647–2081 |
  | | low | 1.00 | 1.00 | 0.96–1.00 | 0.98–0.99 | 17–23 s | 1116–1362 |
  | German (`private`, 83 questions), 1 run | default | 0.94 | 1.00 | 0.94 | 0.99 | 24.3 s | 1326 |
  | | low | 0.94 | 1.00 | 0.92 | 0.98 | 14.7 s | 774 |

  Batch (`golden/batch.yaml`, 3 runs): Correct, Null right and Quote 1.00 at
  both levels; per document median 9.6–9.7 s against 5.8–6.0 s. At `low`
  every answer takes about 38 % less time and tokens, the batch 40 %; the
  same questions are missed (`dms-021`, `dms-023`, `dms-043`), and somewhat
  more answers are partial (Complete 0.93–0.95 against 0.97). Language: one
  Chinese word in 446 German claims at `low` (此前, "previously"), none in
  489 at the default in this run (2 in 1159 in the December runs).
  Runs: `runs/answers-dms2-low-r*.json`, `runs/answers-dmsf-low-r*.json`,
  `runs/batch-low-r*.json`.
- **Runaway replies**: kept with LLM-debug on, the two of the night (both at
  the default level, on the unanswerable `dms-147` and `dms-047`) start as
  correct answers, then loop on inline citations inside the claim's text
  (`[S1] [S1] [S1] …`, `"2025-01-20" [S2] "2025-01-20" [S3] …`) up to
  `ANSWER_MAX_TOKENS`. The answer schema now caps a claim's text, a quote and
  the note on what is missing at 2000 characters (`MAX_TEXT_CHARS`; longest
  seen: 883, 412, 684), which vLLM's grammar enforces, so such a reply ends
  and `clean_text` removes the citations; prompt `4f34c72dca46`. With the
  cap, `dms.yaml` at the default level (2 runs, `runs/answers-dms2-high-r*.json`):
  no failed answer in 300, longest claim 507 characters, Correct 0.99,
  Abstain 0.93–1.00, Complete 0.96, generate median 26.0–26.7 s, the same as
  without it. That the cap ends a looping reply is checked with a 40-character
  limit on vLLM directly.
- **Document search** (`POST /api/v1/search/documents`, `run_next.py
  --documents`): one entry per document, best first, so Doc@k counts
  documents. Against the probe's ten reranked passages (min-max), on
  `dms2-all` and `sds-all`:

  | Run | Doc@1 | Doc@3 | Doc@5 | Doc@10 | Documents (median) | Rerank (median) |
  |---|---|---|---|---|---|---|
  | dms: probe, top 10 passages | 0.62 | 0.83 | 0.87 | 0.95 | – | – |
  | dms: documents, pool 50 | 0.71 | 0.91 | 0.94 | 0.97 | 23 | 1.5 s |
  | dms: documents, pool 100 | 0.71 | 0.92 | 0.95 | 0.97 | 30 | 2.8 s |
  | sds: probe, top 10 passages | 0.65 | 0.88 | 0.94 | 1.00 | – | – |
  | sds: documents, pool 50 | 0.76 | 0.94 | 1.00 | 1.00 | 14 | 0.6 s |
  | sds: documents, pool 100 | 0.76 | 0.94 | 1.00 | 1.00 | 17 | 1.0 s |

  Grouping puts an evidence document first more often than the first
  passage does (dms 0.62 to 0.71). A pool of 100 ranks the same documents
  first and only lengthens the tail, at twice the reranking time, so the pool
  is 50. Runs: `runs/next-{dms,sds}-documents-pool{50,100}.json`,
  `runs/next-{dms,sds}-minmax-rerank-k10.json`.
- **Questions about chosen documents** (`run_answers.py --scope`, ADR 0001):
  each question asked in a conversation scoped to the documents its evidence
  names (the person chose the right documents: an upper bound, not a
  retrieval gain); questions without evidence are skipped, so Abstain covers
  only those that have some. Every turn was read in full: the largest
  prompts were 7.3k tokens (`dms`) and 12.9k (`sds`), far below
  `DOCUMENT_READ_TOKENS`, so the scoped search and long readings are not
  measured here. Against the unscoped answers at the same prompt
  (`4f34c72dca46`, default thinking level):

  | Run | n | Complete | Correct | Shown R | Cited R | Quote | Cit. doc | Generate (median) |
  |---|---|---|---|---|---|---|---|---|
  | dms: unscoped (`answers-dms2-high-r1`) | 150 | 0.96 | 0.99 | 0.96 | 0.96 | 0.99 | 0.76 | 26.0 s |
  | dms: scoped, read in full | 143 | 0.96 | 1.00 | 0.99 | 0.99 | 0.99 | 1.00 | 19.7 s |
  | sds: unscoped | 18 | 1.00 | — | 1.00 | 1.00 | 0.99 | 0.88 | 22.5 s |
  | sds: scoped, read in full | 17 | 1.00 | — | 1.00 | 1.00 | 0.97 | 1.00 | 23.3 s |

  By type (`dms`): multi-hop gains most (Correct 0.87 to 1.00, Shown R 0.84
  to 1.00); cross-lingual answers more often partial (Complete 0.93 to
  0.80); tables keep Shown R 0.91 (their evidence quotes span chunk
  boundaries); the other types hold. Claims per answer: median 5, at most 14
  (unscoped 6 and 19); no claim reached the 2000-character cap. Runs:
  `runs/answers-dms2-scope-r1.json`, `runs/answers-sds-scope-r1.json`,
  `runs/answers-sds-base-r1.json`.
- Next: the agent loop with Qwen4, the `dms` ranking gap, the PDF backend on
  `wb-local`, answer correctness labels, and the open items in
  [BACKLOG.md](../BACKLOG.md).
