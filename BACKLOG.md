# Backlog

Open work and open decisions for the 1.0 line. Feature scope and phases are in
[docs/feature-inventory.md](docs/feature-inventory.md); this file tracks what to
do next and what is still undecided.

## Open decisions

### Threadripper GPU type

Production placement is decided (see the production budget in
[docs/feature-inventory.md](docs/feature-inventory.md)): the Spark serves only
the LLM; embedder, reranker, Docling and NLI run on the Threadripper GPU.
The GPU is an NVIDIA RTX 4000 Ada (20 GB, Ada Lovelace, so FP8 is supported);
about 4.6 GB of it were in use by other processes when it was checked.

- [x] Check the GPU model: RTX 4000 Ada, 20 GB, FP8-capable.
- [x] Rework the production budget: the bf16 plan does not fit in 20 GB.
      Decided layout (build-vs-use, "Production layout"): embedder in bf16
      and Docling on the Threadripper; reranker (bf16) and table reader on
      the Spark next to the LLM, which has the room in production.
- [ ] FP8 embedder and reranker on the Threadripper, as the alternative that
      keeps the Spark to the LLM and the table reader: measure on the golden
      sets first.
- [x] Production Compose files (`deploy/llm/`, `deploy/app/`), frontend
      image, Caddy in front, `data/` shared by API and worker, deployment
      guide (`docs/deployment/`). Validated with `docker compose config`; the
      frontend image built and served on the Spark. Not yet run on the
      Threadripper.
- [x] Two layouts in the same Compose files (`COMPOSE_PROFILES`): a single
      app host with 40–48 GB runs all retrieval models; a 20 GB GPU runs
      the embedder and Docling, the reranker and the table reader on the
      LLM host. Neutral entry point `docs/deployment/README.md`.
- [ ] First deployment on the Threadripper (20 GB layout): GPU memory as
      planned (embedder ~10.7 GiB + Docling ~3 GB next to the ~4.6 GB other
      processes use), the reranker and the table reader reached on the Spark.
- [ ] CI image builds to GHCR (`linux/amd64`, `linux/arm64` on native
      runners), so the app host pulls instead of building.
- [x] API key for the LLM (`LLM_API_KEY`, sent to the chat endpoint and to
      `/tokenize`; on the LLM host vLLM reads it from `VLLM_API_KEY`).
      Still to verify on the Spark: that the Rust frontend of the qwen4
      build honours it (`update-llm.sh` checks for a 401 without the key).
- [ ] API keys for the reranker and the table reader, if they run on a host
      outside the app host's network (20 GB layout): today the firewall
      guards their ports.

### DMS intake API

Built and described in [docs/intake-api.md](docs/intake-api.md). Open:

- [ ] Originals fetched from the DMS when needed instead of kept on the
      Lancy host: the push brings the DMS's key of the file, one configured
      request fetches it, checked against its hash, a bounded cache. Design
      and open questions: [ADR 0003](docs/adr/0003-originals-from-the-dms.md).
- [ ] One worker indexes one version at a time, in push order (one queue
      across all KBs): a first load of thousands of documents takes hours.
      Options: several workers claiming jobs (the claim is one transaction
      already; a document's versions must stay in order), or parsing and
      embedding overlapped within one worker. Measure GPU memory first: the
      20 GB layout has the embedder and Docling on one GPU.
- [ ] A page or table budget for the VLM table pass, above which a large PDF
      keeps TableFormer's cells, so it costs minutes. It changes the parse
      (the cache key, the ingest profile) and lowers table quality on those
      documents: measure on the golden sets first.
- [ ] `update_by_query` failed once on `lancy-chunks-v2` (`failed to parse
      field [embedding] of type [knn_vector]`; k-NN derived source is on,
      OpenSearch 3's default): a KB rename over whole KBs (up to 31,000
      chunks), run right after a `delete_by_query` that removed about 53,000
      chunks. Not reproduced: flushed, merged, and reopened indexes, chunks
      updated before and after a flush, whole KBs copied and updated, and
      single live chunks all update, and `_reindex` works. The flag updates
      and deletes of `lancy.intake` raise on any failed document instead
      of counting it (`intake._checked`). If it recurs: the same delete and
      rename on a copy of the index. Should flags on chunks have to go, the
      search filter can come from the app database instead (a `must_not` on
      the `doc` paths of hidden versions, kept per KB in the API process).

## Lancy 0.x heuristics: check before adopting

Lancy 0.x accumulated retrieval and chunking heuristics, each added to fix one
observed case, several of them fixed again later. None is ported by default.
Each one is either replaced by a component capability or adopted only after it
wins on the golden sets. The list comes from Lancy 0.x's changelog and commit
history.

**Reranking and context budgets**

- [x] **LLM reranking budget rules** (0.5.0, 0.5.1): whole chunks within half the
      context; when the pool exceeds the budget, each candidate is cut to the
      passage with the most query terms; the output parser salvages malformed
      rankings. In 1.0 the cross-encoder scores each chunk on its own, whole:
      vLLM rejects an input over `--max-model-len` (HTTP 400) instead of
      truncating it, and a fact at the end of a 4,000-token passage scores
      0.9986 (0.09 without it). Chunks are capped at 1024 tokens against the
      reranker's 4096; the KB statistics count chunks over the reranker budget
      (`RERANK_MAX_TOKENS` minus `RERANK_RESERVE_TOKENS` for query and prompt).
- [x] **Token budgets estimated from characters** (`chars / 3.5`, 60 % of
      `num_ctx` for expand-context and batch analysis, half for reranking). Table
      padding and other markup made the estimate wrong. In 1.0: real token
      counts from the tokenizer (vLLM's `/tokenize`), budgets per model profile.
      In place: chunks counted with the embedder's tokenizer (`tokens`), the
      reranker's budget against those counts, batch analysis measured by
      vLLM's `/tokenize` with the prompt as sent.
- [x] **Follow-ups answered from the previous answer's citations** (0.5.1
      follow-up fix). In 1.0 the agent decides whether to search again; the
      conversation's evidence pool stays available.
      In place: a follow-up starts from the previous turn's passages (cited
      first) and the agent loop decides whether to search again
      (feature-inventory, Follow-up questions).

**Chunking and ingestion**

- [x] **Chunk sizes per embedding model** (`max_chunk_tokens`, presets 256 / 512 /
      480 / 1024 from 0.3.5, aligned to each embedder's context; tokens estimated from
      characters, so padding used up the budget). In 1.0: HybridChunker counts
      with the embedder's tokenizer; chunk size is one of the measured settings
      in the chunking strategy comparison, not a per-model preset.
      Measured instead of preset: 512, 1024 and 2048 tokens on `dms` and
      `sds` (eval-plan); 1024, counted with the embedder's tokenizer, is the
      default.
- [x] **Character clean-up after Docling** (0.x: `6f38040` stripped NUL bytes,
      which Docling emitted for unmappable glyphs in chapter titles, from
      content, title and metadata; `82b6699` normalised PDF and email text to
      NFC because Docling returned decomposed umlauts). In 1.0
      (`parsing.clean`, applied when a document is chunked): NFC and control
      characters removed, private-use glyphs and U+FFFD counted per document
      in the ingest report. Private set, hybrid: R@1 0.52 → 0.58, nDCG@10
      0.67 → 0.70; reranked unchanged. Counted in the parse caches with
      Docling 2.145: SDS and DMS clean; the private corpus has 85 of 512 files
      affected: combining marks 240, control characters 4,120, private-use
      glyphs (icon and bullet fonts) 6,083, U+FFFD 2,813, NUL 0. In 1.0: NFC,
      control characters removed, private-use glyphs and U+FFFD counted per
      document in the ingest checks, and the BM25 effect measured on the
      private set (the scorer's NFKC hides decomposed umlauts from the eval,
      but not from keyword search). A wrong but valid character (wb-018:
      `‘` read as `Ô`) is not caught this way; see the PDF backend comparison
      under parsing.
- [x] **Deduplication by file hash skips re-chunking** (noted with the Docling 2.132
      upgrade in 0.4.0): after a parser or chunker change, unchanged files kept
      their old chunks until a full reset, so a KB mixed two chunking
      versions. In 1.0: each version records its ingest profile
      (`parsing.profile`), versions under an earlier one show as stale, and a
      re-index queues them from their stored files (docs/intake-api.md); a
      document's chunks are replaced, never added to. Corpus KBs: the corpus
      ingest re-indexes every file, with the same replacement.
- [ ] A change of the embedding model: a re-index would mix vectors of two
      models in one index meanwhile. Index versioning (feature inventory, P1):
      a second index, filled, then swapped in (an OpenSearch alias).
- [ ] Re-embed only the chunks that changed on a re-index (their IDs are
      content-derived, so an unchanged chunk is known before embedding).
- [x] **Query instruction prefix for the embedder** (0.3.9 auto-enabled the
      Qwen3-Embedding and nomic prefixes): asymmetric embedders need an
      instruction on the query side only. Check that 1.0 sends Qwen3-Embedding's
      query instruction and no instruction on documents; measure with and
      without.
      Measured (eval-plan): equal once reranked; without the reranker ahead
      on the private set (R@1 0.52 → 0.61), within a question on DMS and SDS.
      Sent on queries only (`EMBED_QUERY_PREFIX`); kept.

## KBs and permissions

Decided (2026-11-05): login against the company's AD over LDAPS, as in Lancy
0.x, direct groups only (`memberOf`, no nested groups); group changes take
effect at the next login; admins map groups to KBs through admin endpoints;
one KB per question, fixed for a conversation.

- [x] Accounts, sessions, KB registry and groups per KB, admin endpoints,
      service tokens, the KB filter inside every search, the user on answer
      records (`lancy.auth`, `lancy.kbs`; `tests/test_auth.py`, offline, with
      ldap3's mock directory). LDAPS verified against the lldap test directory
      on the Spark ([deploy/dev/ldap-test/](deploy/dev/ldap-test/)).
- [x] Restricted golden questions (`eval/check_access.py`): results in
      [docs/eval-plan.md](docs/eval-plan.md).
- [ ] Against the company's AD: bind name (`{username}@domain` as UPN or a
      DN template), base DN, whether a service account is needed for the
      lookup, the CA certificate, the admin group's DN.
- [x] Login limit (`auth.login_wait`, counted in the event log): after
      `LOGIN_MAX_FAILURES` (5) failed logins for a user name since its last
      success, or `LOGIN_MAX_FAILURES_PER_ADDRESS` (20) from an address,
      within `LOGIN_WINDOW_MINUTES` (15), a login is refused with 429 and
      Retry-After before the directory is asked; blocked attempts are logged
      and not counted. Keep the per-user limit below AD's lockout threshold.
- [ ] The client's address behind the frontend: Next.js passes a client's
      `X-Forwarded-For` through as sent and adds none of its own on the
      rewrite, so the per-address limit and the logged addresses are only
      as good as the TLS proxy in front. In the deployment it must set
      `X-Forwarded-For` to the client's address, replacing any the client
      sent (nginx: `proxy_set_header X-Forwarded-For $remote_addr`), and the
      backend's `FORWARDED_ALLOW_IPS` must name the frontend host. The
      per-user limit does not depend on it.
- [x] Data retention (`lancy.retention`, `/admin/retention`): one rule each
      for chats with their answer records (a chat by its last turn, API
      answers by their own age), raw LLM exchanges and the event log; each
      off or a period; applied daily when on, or at once by an admin, each
      run an event. Off by default: the periods are the deployment's
      decision (the log holds user names and addresses of logins).
- [x] Login settings in the administration (`/admin/directory`): the method
      (LDAP or OIDC), its fields checked as they are typed, a check without
      any user (LDAP: connection and certificate, lookup account, base DN,
      admin group; OIDC: discovery, client ID and secret), an optional test
      login (LDAP with a test user; OIDC in a window at the provider, no
      session), save. Optional fields and steps are marked as such and say
      what they add. Each method keeps its own fields (admin group and CA
      included), so switching keeps the other's settings. Save, on every
      admin page, is active only with unsaved changes and no invalid field.
      The first admin is a local account until the login works.
- [x] OIDC (`lancy.oidc`): authorization code flow with PKCE as a confidential
      client; the ID token's issuer, audience, expiry and nonce checked, its
      signature not (see build-vs-use); groups from the ID token or userinfo.
      Verified against Keycloak ([deploy/dev/idp-test/](deploy/dev/idp-test/)):
      check, test login, login through the provider's form and by single
      sign-on, a wrong password kept at the provider.
- [ ] OIDC logout ends only Lancy's session, not the provider's; add the
      provider's end-session endpoint if users expect it.
- [ ] Group suggestions from the OIDC provider: Lancy suggests the groups it
      has seen at logins; reading the provider's groups needs its admin API.
- [ ] The test provider and the test directory in the service tests (both
      checked by hand so far).
- [ ] Several KBs in one question: `HybridRetriever` filters on a list
      already; the API and conversations take one KB.
- [x] Conversations a user deleted stay in the app database (hidden) with
      their answer records until the retention rule for chats removes them.

## Retrieval

- [ ] Neighbour and full-document expansion (P0 in the feature inventory,
      not built): a passage that answers only with its neighbours, or a
      question about a whole document, gets the surrounding chunks or the
      document. Candidates: Haystack's `SentenceWindowRetriever` (neighbours
      by `doc` + `part` and `chunk_index`; works on our index), an `expand`
      tool for the agent (the parent section, which needs parent pointers on
      the chunks) and `read_document` (the whole document, in passes when
      longer than the context, as batch analysis reads it). Measured on the
      golden sets' `multi_hop` questions.
- [ ] Contextual chunk blurbs (P1; Anthropic's "Contextual Retrieval"): at
      ingest, the LLM writes 50–100 words per chunk on where it sits ("this
      passage is from the root-cause section of 8D report 2026-014 on the
      KS 350 slicer, about the belt tension …"), put before the chunk for
      keyword search and the embedding. Helps chunks that say little alone:
      table fragments, "see above", bare lists. Cost: one LLM call per chunk
      at ingest (about 31,000 for the private set); vLLM's prefix caching
      computes the shared document prefix once per document. Candidate:
      Haystack's `LLMMetadataExtractor` (runs a prompt per document and
      stores the reply as metadata); check that it can send the whole
      document as a shared prefix, otherwise a small component of our own.
      Measured on the golden sets before it is kept.
- [ ] German decompounding: OpenSearch's `hyphenation_decompounder` needs a
      hyphenation grammar and a word list that it does not ship. The first runs
      use the built-in `german` analyzer (stemming, ß/ss folding); decompounding
      is added as a measured change.
- [ ] Qwen3-Embedding-8B against the 4B on all golden sets (quality ceiling)
- [x] Lancy 0.x retrieval lessons applied: keyword search on a `search_text`
      field of file name (underscores as spaces) + heading path + text, BM25
      `b = 0.6` on it. Hybrid against Lancy 0.x hybrid, see
      [docs/eval-plan.md](docs/eval-plan.md): DMS now above on every metric,
      SDS above on R@1, MRR and nDCG@10, below on R@5/R@10.
- [ ] SDS recall gap to Lancy 0.x hybrid (R@5 0.88 vs 0.97, R@10 0.91 vs
      1.00): the misses are aggregation and table questions without a product
      name, answered by one row in one small section. HybridChunker merges
      small chunks only under the same heading, so an SDS sheet stays at 16
      section chunks at any `max_tokens`. Next: merge small chunks across
      headings up to a minimum size (Lancy 0.x merged chunks under 50
      characters forward).
- [x] Reranker settings, measured on all three corpora (min-max hybrid +
      Qwen3-Reranker-4B):
  - candidates: 50 (`RERANK_CANDIDATES`). 20 loses recall (private R@10
    0.80 vs 0.88), 100 adds nothing and doubles the latency.
  - document title before the chunk in the reranker's input
    (`RERANK_DOC_TITLE`): SDS R@1 0.39 → 0.77, private 0.69 → 0.78, DMS
    0.64 → 0.67. Without it the reranker cannot tell ten sheets with the same
    sections apart.
  - instruction for this domain in the reranker template
    (`deploy/app/qwen3_reranker.jinja`) instead of "Given a web search
    query": DMS nDCG@10 0.83 → 0.86, SDS R@5 0.94 → 1.00, private one
    question lower (R@1 0.78 → 0.75).
- [ ] Ranking gap to Lancy 0.x + Gemma reranking on DMS: R@10 0.96 vs 0.93,
      but R@1 0.69 vs 0.84 and nDCG@10 0.86 vs 0.91. SDS and the private set
      are above Lancy 0.x + Gemma. Against Gemma, 7 questions lose rank 1 and
      1 gains it. In 5 of the 7 the evidence is at rank 2 or 3 behind another
      chunk of the same document: an overview chunk (a declaration's header, an
      8D report's cover table, an attachment's provenance line) that matches
      the question's names (customer, machine, document type) but not what it
      asks (a date, a confirmation, lot numbers). The cross-encoder rewards the
      entity match; Gemma reads the question. Candidates: Qwen3-Reranker-8B as a
      ceiling check, a stricter reranker instruction ("contains the answer, not
      only the same names"), the agent loop's sufficiency check. The
      150-question set marks the questions where this trap applies in their
      `notes` ("Ranking trap"); measure candidates on `dms2`.
      A stricter instruction ("the specific information the question asks
      for, not only the same names") left DMS R@1 unchanged (6 questions gain
      rank 1, 6 lose it), raised SDS nDCG@10 0.95 → 0.97 and private R@1
      0.78 → 0.81, but lowered DMS answers (Correct 0.79 → 0.76, `multi_hop`
      0.60 → 0.33): reverted (2026-11-05). Reranker changes are scored on
      answers too from now on, not on evidence ranks alone. The rest of the
      gap goes to the agent loop and to reranking against the question's
      parts; the 8B reranker as a ceiling check stays open.
- [x] The reranker instruction describes the corpus ("a manufacturer's
      technical, quality or regulatory documents"), so it is configuration:
      `RERANK_INSTRUCTION` per deployment, and per KB through
      `PUT /api/v1/admin/kbs/{kb}` (`rerank_instruction`). vLLM's
      `/v1/rerank` passes only query and document to the chat template, so
      Lancy sends the instruction in the query, in Qwen3-Reranker's
      `<Instruct>:`/`<Query>:` lines, and the template passes such a query
      through; it keeps only a generic default. With the deployment's text
      the prompt is the same as before, byte for byte (test). The admin UI
      sets it with the P1 admin RAG settings, each change backed by an eval
      run.
- [x] Reranker timeout: `JinaRanker` uses httpx's default 5 s timeout and does
      not check the HTTP status. `VllmRanker` (`backend/src/lancy/ranking.py`)
      subclasses it with `RERANK_TIMEOUT_S` (60) and `raise_for_status`; request
      and response handling stay JinaRanker's. The probe returns timings per
      step and the eval runs record them. Rerank latency at 50 candidates on
      the Spark (shared with Gemma): median 0.5 s (SDS), 1.2 s (DMS), 2.3 s
      (private, p95 3.7 s); embedding about 85 ms, search about 30 ms.

- [x] Retrieval settings at runtime (`lancy.retrieval_settings`, the
      admin's General page, `/api/v1/admin/retrieval`): reranker candidates
      (5–300), passages for the answer (3–30), agent searches (0–10), saved
      over the deployment's `RERANK_CANDIDATES`, `ANSWER_PASSAGES`,
      `AGENT_SEARCHES`, back to them on reset; the probe and the eval use
      them too. The k-NN sub-query fetches at least as many candidates as
      the pool, so a pool over 100 is filled from both sub-queries.
- [ ] Answer records do not record the retrieval settings in force; add
      them if a changed setting has to be traced per answer.
- [x] The LLM at runtime (`lancy.llm_settings`, Administration › LLM,
      `/api/v1/admin/llm`): endpoint, model and thinking settings saved over
      the deployment's, only after a check (endpoint, model and context
      length, a tool call, JSON-schema output); the API's LLM client is made
      again on save, the batch runner takes the one in force per document.
      The key stays `LLM_API_KEY` in the environment, as the directory's
      secrets do.
- [ ] BM25 statistics are index-wide: all KBs share `lancy-chunks-v2`, so the
      ranking inside one KB shifts when another KB is added or removed (and
      the approximate k-NN graph changes as the index grows). Measured
      2026-11-03 after adding about 120,000 chunks of experiment KBs: SDS
      scores unchanged, 14 of 18 hybrid passage lists in a different order
      below the evidence. Eval comparisons are therefore run side by side.
      In production the KBs share the index the same way; if per-KB ranking
      matters, measure an index per KB (the index has one shard, so the
      statistics are index-wide already; `dfs_query_then_fetch` only evens
      them out across shards).
      The experiment KBs (`wb-cc`, `wb-tv`, `wb-pp`, `*-tw`, `*-tv`, …) can be
      removed once their results are recorded.
- [x] Metadata filters per KB (`lancy.filters`): an admin chooses which
      fields a KB offers (the fixed fields, `detected_language`, any
      `extra.<key>`) and which a push must carry. A filter matches any of a
      field's values, a date by range or by years; it sits inside both
      sub-queries next to the KB filter. Applied in the chat (fixed per
      conversation, the agent's `search` bound to it, recorded on each
      answer record), the probe, the chunk browser, batch selection (also
      pasted DMS numbers, paths or file names), the intake (422 without a
      required field) and the admin document lists. No filter set: retrieval
      unchanged on all three golden sets (eval-plan).
- [x] Metadata on the corpus KBs: `python -m lancy.metadata --kb … --manifest
      …` sets the manifest's fields on indexed chunks (no parsing or
      embedding); the corpus ingest takes `--manifest`. `dms2-all` and
      `sds-all` filled from `eval/corpus/dms.manifest.yaml` and
      `sds.manifest.yaml` (new: type, language, revision date per sheet).
- [x] Language detection at ingest (`detected_language`, per part, py3langid
      over the part's text), beside the `language` a DMS pushes. Agrees with
      the manifest on all 72 DMS documents and 20 SDS sheets; `wb-all` not
      backfilled yet.
- [ ] The agent choosing filters itself (`search(query, filters)` in the
      feature inventory): measured on its own before it is offered.
- [x] Dates in the Swiss format in both UI languages (`frontend/src/lib/dates.ts`:
      31.12.2026, 14:05; day and month in the chat list); dates are typed as
      31.12.2026 (`DateInput`), since the browser's date input shows the
      browser's own format.
- [ ] The date format as a deployment setting, if a deployment needs another.
- [ ] A conversation keeps its filter when the admin later removes the
      field from the KB; it is applied as stored and shown only while the KB
      still offers the field.

## Answers

- [x] Answer path (`lancy.answer`, `POST /api/v1/answer`): the reranked top 10
      passages get handles S1…; Gemma writes claims under a JSON schema whose
      citation field is an enum of those handles, each citation with a verbatim
      quote matched against the cited passage; status answered / partial /
      insufficient evidence plus what is missing. Eval without a judge
      (`eval/run_answers.py`, `eval/score_answers.py`); results in
      [docs/eval-plan.md](docs/eval-plan.md).
- [x] Answer correctness, deterministic: the model's own status is not
      reliable (it can answer "which products" with one of six and report
      "answered"). `key_facts` per question (label format in
      [docs/eval-plan.md](docs/eval-plan.md)), scored by `score_answers.py`
      as Facts and Correct; on `dms` for now.
- [ ] `key_facts` for the SDS and private golden sets.
- [ ] LLM judge for answer correctness and faithfulness, calibrated against
      human labels (P1); key facts check what an answer must state, not what
      else it claims.
- [ ] Answer records (audit trail, P0): user, question, sources with chunk IDs
      and document revisions, claims, model, prompt version, timings. In
      place; each source records DMS ID, revision, version and whether it was
      superseded or invalid.
- [x] Multi-part questions answered in part (9 of the 25 failures with the
      evidence shown, eval-plan): closed by the fuller answers. On the
      current prompt (three runs) 8 of the 9 are correct in every run;
      `dms-109` answers both parts but picks the wrong row for the second
      (the newest machine of the table, not of the seven updated). No
      failure is a left-out part any more, so the schema listing the parts
      is not built.
- [ ] Abstains with every evidence group shown (5 of the 12 failing `dms2`
      questions): "the current software" without knowing which release is
      current (`dms-064`; the metadata in the source blocks below), a part
      stated but answered as insufficient (`dms-105`), a report's header
      taken for its content (`dms-120`), "the French bakery" not linked to
      the customer's name (`dms-032`).
- [ ] `dms-043` "Welche Version ersetzt KD-SW 2.9" reads both ways (the
      version that replaces 2.9, or the one 2.9 replaces); the label takes
      the second, the model answers it in its `missing` note. Rephrase the
      question. Decision for the golden-set owner.
- [ ] Golden labels that ask for more than the question (6 failures, about
      4 points of Correct no answer to the question as asked can reach):
      phrase those questions explicitly, or drop the extra key facts.
      Decision for the golden-set owner.
- [x] Document metadata in the source blocks (type, the DMS's status,
      revision, release date; corpus KBs from their manifest): Correct
      0.91–0.93 → 0.93–0.95, `dms-105` and `-120` right in every run; Abstain
      0.93 → 0.80–0.87 through two false-premise questions answered with the
      right facts but status "answered" (eval-plan). Kept. `dms-064` ("the
      current software") still fails.
- [ ] False-premise questions corrected but reported "answered" (`dms-147`,
      `-148`) since the metadata in the sources: a prompt sentence keeping
      them "insufficient_evidence", measured, if the status matters.
- [ ] The deployment's own company name in the prompt (`dms-098`).
- [x] An answer whose reply ended with `finish_reason` "stop" but was not
      valid JSON (an unterminated string at character 2,403; `dms-090`,
      once in about 900 answers on 2026-11-07, under vLLM's structured
      output with the JSON schema): now `InvalidReply`, recorded as a failed
      answer with the reply and its prompt in `llm_io`, LLM debug on or off;
      no retry, since a streamed answer's claims are already on screen.
- [ ] When it recurs: reproduce from the recorded exchange, then decide
      between a vLLM/xgrammar issue and a retry.
- [ ] Abstention by reranker score: a threshold only once it is calibrated on
      the golden sets' must-abstain questions.
- [x] Answer language: named in the prompt (decided 2026-11-05). Writing
      freely and translating the claim texts in a second call scored Correct
      0.81 against 0.79 and Lang 0.99 against 0.98, at +0.6 s median; the
      variants trade questions mostly through the prompt's wording, and the
      translation once dropped a measured value, which no check catches. With
      the current corpus and parser defaults, naming the language no longer
      costs German answers (eval-plan).
- [ ] The agent's turns are streamed in the chat (tool calls with
      `tool_choice: required`): run `golden/dms-followups.yaml` through the
      stream route on the Spark and compare exit reasons and scores with the
      JSON route, which does not stream them.
- [ ] Say in the chat when the models are busy, from vLLM's `/metrics`
      (`num_requests_waiting`), if the turn and token count do not explain a
      wait well enough.
- [ ] Answer latency on an idle Spark: the eval runs so far shared the GPU with
      an ingest (generation median about 4 s, max about 35 s).
- [ ] Prompts as Haystack `ChatPromptBuilder` templates
      ([docs/build-vs-use.md](docs/build-vs-use.md)); the answer prompt is a
      Python format string so far.
- [x] Streaming the answer to the UI (see Frontend).
- [ ] One private must-abstain question is answered from a filled-in exercise
      sheet: check the label or the table's header before tuning for it.
- [x] Failed turns are recorded (`lancy.answering`, `lancy.records`): an
      answer that fails (a model endpoint down, the token limit, a reply
      that is not JSON) writes a record with status `failed`, the
      exception's class in `error` (not its message), the question, KB,
      conversation and filter, no claims or sources. The chat shows it with
      its error and a Retry button, also after a reload; follow-ups skip it;
      the statistics count it; retention treats it like an answer.

- [ ] Qwen4 slips Chinese words into German answers: 2 of the 180 German
      answers of the three `dms2-all` runs (`dms-072` "此前", `dms-120`
      "同样"), none of Gemma's; two more put English sentences into a
      claim's text instead of its quote. Check again at a lower thinking
      level; if they stay, flag or regenerate a claim written in another
      script than the answer's language.
- [ ] Qwen4's thinking level (`reasoning_effort` in its chat template:
      xhigh, high, low, off; high when unset, as now): a setting passed
      through to the LLM, and `low` measured against `high` on `dms2-all`,
      the follow-ups and the batch set (Correct, Abstain, Quote, generation
      time, token-limit hits) before it changes. One follow-up ran past the
      old 16384-token limit at high.

## Batch analysis

- [x] Process a full document (`lancy.analysis`, `POST
      /api/v1/kbs/{kb}/analyze`): typed questions (text, yes or no, number,
      one of given choices) answered from the document's whole text, each
      with a verbatim quote checked against it, null where the document does
      not say. Longer than the model's context: read in parts, the part
      answers combined by one more call; more than `ANALYSIS_MAX_PARTS`
      (8) parts: skipped. Lengths from vLLM's `/tokenize`.
- [x] Jobs (`lancy.batch`, `/api/v1/batch/jobs`, the Batch page): many
      documents found by name, one runner in the API one document at a
      time, results recorded per document, stop, continue (missing and
      failed), delete, CSV and JSON export; saved question sets. The `batch`
      token scope covers the routes.
- [x] Checked by hand on the five DMS 8D reports, four questions: the yes or
      no answers took two prompt rules (a short line is a full quote; a
      stated negative is no, not null) to come out right in all five.
- [x] A small golden set for batch analysis (`eval/golden/batch.yaml`, 97
      labels; `run_batch.py`, `score_batch.py`; eval-plan). First change
      measured with it: yes or no wherever the document settles the
      question (`analysis-3`), Correct 0.93–0.94 → 0.96–0.97.
- [x] Dangerous goods asked of a sheet with a UN number and a transport
      class: null on 3–4 of 5 sheets under `analysis-3` with Gemma; right on
      every sheet in every run with Qwen4-35B-A3B (docs/eval-plan.md).
- [x] Batch jobs in data retention: a fourth rule removes jobs with their
      results by their last activity (finished, or created when never
      finished); a running job and the saved question sets stay.
- [ ] The chat and a batch share the LLM: one batch document at a time keeps
      the chat responsive on dev data; check with a long document under load.
- [x] Select a batch's documents by pasted lines (DMS numbers, paths or
      file names; `POST /api/v1/kbs/{kb}/documents/match`), the lines not
      found left in the box; or by the KB's filters.
- [x] Direct mode (`analysis.direct`, `"instruction"` on a job or set): one
      instruction put to each whole document, the reply kept as Markdown,
      copied per document or downloaded as a zip; skipped as too long when
      the reply would not fit beside the document. Checked once on an 8D
      report of `dms2-all` with Qwen4 35B-A3B (48 s, structure kept).
- [x] Save a set from a job's result view (its questions or instruction).
- [x] Room for a thinking model's reasoning: `REASONING_TOKENS` (16384) on
      top of each batch reply, `ANSWER_MAX_TOKENS` 16384 by default; two
      questions under Qwen4 had hit the old 800-token reply limit.
- [x] Batch progress: the document under way pulses in the bar and its row,
      with the chat's loader and its seconds counted from the server's start.
- [ ] Direct mode on the real use case: about 25 regulations rewritten for a
      changed process; check the rewrites keep all unchanged content, and how
      the chunk text (each chunk led by its heading path, heading levels
      lost) serves as the source of a rewrite.

## Agent loop

Built (`lancy.agent`, `"agent": true` on the answer request): the first search
is the question; Gemma, through Haystack's `Agent` with every turn a tool call,
either searches for a missing part (up to `AGENT_SEARCHES`, a repeated query
refused) or calls `done` with each part of the question and its source; the
answer is written over the whole evidence pool. Steps, exit reason, tool calls,
tokens and the part check are in the response and the answer record. Measured
in [docs/eval-plan.md](docs/eval-plan.md).

- [ ] The agent loop with Qwen4-35B-A3B, the LLM since 2026-12-10: built and
      measured on Gemma, which made one tool call per turn; Qwen4 may make
      several. Check that the loop handles them (each search counted against
      `AGENT_SEARCHES`, `done` alongside a search), then score `--agent` on
      `dms2-all` against the plain answer, three runs each.

- [x] Default: off (2026-11-05). On the domain reranker instruction the
      agent scores the same as the plain answer (Correct 0.79), `multi_hop`
      0.60 → 0.56, at 2.2 times the tokens; 19 of 150 runs end at the step
      limit instead of calling `done`. It stays an option of the request
      (`agent`) and of the UI. Candidates to make it pay off: the pool ordered
      by the parts (measured next), a budget the model sees, a closing check
      that only parts without a source trigger another search (the pool
      ordered by the parts did not help).
- [x] Rerank against the parts, not the whole question (after
      [arXiv 2608.00585](https://arxiv.org/abs/2608.00585)): the pool
      ordered by each passage's best score against the question or a part.
      Measured and not kept: Correct unchanged (0.78–0.79), `multi_hop`
      0.56 → 0.40 (eval-plan).
- [ ] Multi_hop failures split by cause: evidence never in the pool (the
      agent's job) or in the pool and not used (`dms-098`, `-105` with every
      group shown). The second needs other levers (the answer prompt, the
      pool's order, fewer passages). Check also whether each `multi_hop`
      question needs its hops; benchmarks find many answerable without them
      ([AgenticRAGTracer, arXiv 2602.19127](https://arxiv.org/abs/2602.19127)).
- [x] A repeated query ends the loop (a `before_tool` hook sets Haystack's
      `stop_run`, exit reason `repeated_search`): Gemma, once it repeats a
      query, repeats it until the step limit. The answer is written from the
      pool as it is.
- [ ] Over-extension: agents stop too early or search too long (same
      source). Stopping early is blocked by the required tool call; watch
      searches per question type in the runs, and whether easy types gain
      anything for their extra turn. Agentic RAG commonly costs 3–5 times
      the tokens of a plain answer; if easy types gain nothing, route them to
      the plain path.
- [x] UI: the agent's steps live, reported by the tools as they run and
      sent as server-sent events ([docs/build-vs-use.md](docs/build-vs-use.md)).
- [ ] The evidence pool as Haystack agent state (`state_schema`,
      `outputs_to_state`) and the request's KB through `hook_context`,
      instead of a closure: the native form once hooks or more tools need
      the pool. Equivalent today.
- [ ] Endpoints without `tool_choice: required`: Haystack's `on_exit` hook
      can send the model back when it stops without calling `done`. Only if
      another LLM endpoint is added.
- [ ] More tools (`read_document`, `expand`, `exact_search`) only where the
      failures show a need; large results through Haystack's tool result
      offloading.

## Frontend

Built (`frontend/`, Next.js App Router, Tailwind; the layout of Lancy 0.x's
chat): login, the chat with KB picker (fixed once a chat has a question),
the agent and superseded options, answers as claims with citation chips,
the documents panel (passages by document, cited ones framed, cited quotes
highlighted, superseded and invalid marked, revisions), the agent's searches
and part check, and the setup page for the directory (settings, a step-by-step
test with a test user, save). English and German (Swiss spelling). The
browser never holds the token: login sets the HttpOnly cookie, and Next.js
forwards `/api` to the backend. Checked in headless Chromium.

- [x] Document search, v1: a new inquiry is a question or a search
      (`/search`); documents from the reranked pool with their passages,
      name and DMS-ID matches, the side panel and the viewer on a found
      document. Measured in `docs/eval-plan.md`.
- [x] Document search v2, first iteration: "Ask about these documents"
      from the search or an answer's documents, a chat scoped to them, read
      whole when they fit, else searched ([ADR 0001](docs/adr/0001-ask-about-documents.md)).
- [ ] Document scope, open: answer quality at 50k to 200k tokens, several
      full readings at once, and mixed scopes (ADR 0001, open questions).
- [ ] Document scope read in full: a free-form answer instead of claims
      with citations. Over whole documents the model writes many claims,
      each a structured object with its citations and quotes; a summary or
      a comparison may need 15 or more, which runs into the output limit and
      the claim-length cap (a first full reading looped on inline quotes
      into one 2000-character claim, a known runaway). Measure on the scoped
      golden runs: claims per answer, output tokens, answers that hit a
      limit; then try free Markdown with citations by handle only (no
      quote per citation), checked after the fact, against the claims.
- [ ] Document search: longer lists than the pool gives. A keyword-only
      search after the hybrid one, its further documents appended below
      the ranked ones, and a count of all documents holding the words.
- [x] Document search: searches in the history beside the chats
      (`lancy.searches`): saved with their result when they run, opened
      again without searching, the checked documents kept, searched again
      on request; the same search run again updates the saved one.
- [ ] Document search: "Analyse these documents" from the checked results,
      opening batch analysis with them chosen, in direct mode by default;
      the path for more documents than a chat's scope (10), and for reading
      everything of a scope too long to read in full.
- [x] Open follow-ups, first iteration: from turn 2, "Open" answers the
      next question freely in Markdown from the previous answer and its
      sources, citing by handle, no quote check, marked as open; copied or
      downloaded as Markdown ([ADR 0002](docs/adr/0002-open-follow-ups.md)).
- [ ] Open follow-ups, measured: a golden set of transformations (table,
      email, simplification, translation, summary) over first turns of
      `dms-followups.yaml`: key facts kept, figures that occur in no source,
      handles removed, language, time; the same requests as ordinary
      follow-ups for comparison (ADR 0002). Then the open questions there.
- [ ] Suggested questions under an answer, as Lancy 0.x had them (its
      answer JSON carried `follow_up_questions`, shown as "Suggested
      follow-up"): two or three follow-ups the sources can answer, a click
      asks one. Generated with the answer (one more schema field) or by a
      small call after it; measure what it costs the answer's time.
- [ ] Memory per user: what a person asks about (machines, document types,
      their role), kept with their account, shown to them and deletable;
      it shapes the suggested questions. Decide what is kept and for how
      long under the data retention rules.
- [ ] Agentic follow-ups that act on an answer: "summarise this as a
      Markdown file to download", "compare @doc1 with @doc2". Needs
      @-mentions in the composer, offering the documents of the
      conversation's cited and found sources, and tools beyond search (write
      a file, read named documents whole, as a document scope does).
- [ ] Keyword search over the document type: a type is often not in the
      name ("OQ Plan" for "Wirebonder Jameson"), so "OQ Jameson" finds the
      plan only through its text. Measure adding `document_type` to the
      keyword fields; the type filter covers it meanwhile.
- [ ] Low priority: back in a chat whose answer is still being written. Today
      the answer is finished and recorded on the server, but the chat shows
      only the earlier turns and refuses a new question (409) until it is
      done and the page is loaded again. First step: the conversation says
      an answer is under way, the chat shows it as being written and loads
      it when recorded. Then: reconnect to the stream (the events kept per
      running answer, replayed to a new client) for live progress.
- [ ] Frontend majors as their own migration: React 19 with Next 16 (which
      also ends the PostCSS override in `package.json`: Next 15 bundles a
      PostCSS with known advisories, lifted to 8.5.35), TypeScript 7,
      lucide-react 1.x.
- [x] Conversations (`lancy.conversations`, `/api/v1/conversations`): per
      user, ownership checked on every route, one KB each, turns as answer
      records; the sidebar lists them by period with a filter, rename and
      delete; each at `/c/{id}`. Follow-ups go through the agent loop,
      starting from the previous turn's passages (feature-inventory).
- [x] A golden set of follow-ups: `eval/golden/dms-followups.yaml`, 7 chains
      of 4 turns (references back, another aspect, a topic switch,
      unanswerable follow-ups), run as conversation turns
      (`run_answers.py --conversations`); first run with Qwen4: Correct 0.96,
      Abstain 1.00 (eval-plan).
- [x] Follow-up searches name the occasion a turn refers to (a service
      visit, a complaint, a measurement) with the conversation's
      identifiers: `dmsf-07-2` right in 3 of 3 runs against 1 of 2
      (eval-plan).
- [x] Runaway replies: Qwen4 now and then loops on inline citations inside
      a claim's text until `ANSWER_MAX_TOKENS` (4 seen, all on English
      questions, two of them unanswerable). Contained by `MAX_TEXT_CHARS` in
      the answer schema; on `dms2-all` no failed answer in 300 and the scores
      unchanged (eval-plan).
- [ ] Thinking level: `low` measured against the default (eval-plan): same
      correctness, 38 % faster, somewhat more partial answers. Decide which
      level the deployment uses.
- [x] Streaming (`/answer/stream`, server-sent events): the searches as they
      run, then each claim as it is written, then the whole answer.
- [ ] API types from the OpenAPI schema for every route. In place: the
      schema exported (`python -m lancy.openapi` → `frontend/openapi.json`),
      types generated (`npm run api-types` → `src/lib/api-schema.d.ts`), CI
      checks both are current; `api.ts` takes the types of routes with a
      response model from it (Me, claims, citations, steps, KB stats,
      retrieval settings, KB filters, the event log's query). Left: 59
      routes return a plain `dict` and are typed by hand, and some models
      carry `dict` fields (`Answer.agent`, position chunks, parsed blocks,
      conversation filters, retention counts). Each gets a response model,
      then its hand-written type becomes an alias. Output models also need
      `json_schema_serialization_defaults_required`, so fields with a
      default are not optional in the generated types.
- [x] Stop a running answer: the Stop button replaces Send while an
      answer streams; `POST /api/v1/conversations/{id}/answer/stop` cancels
      the conversation's answer task (the LLM request with it), the turn is
      recorded with status `stopped`, the claims complete until then (quotes
      checked) and the passages they were written from, and the stream ends
      with a `stopped` event. One streamed answer per conversation at a time
      (409 otherwise). Follow-ups skip stopped turns, like failed ones. Not
      yet tried against vLLM: check that the cancelled request frees the GPU
      at once (vLLM aborts a request whose client disconnects).
- [x] Passages rendered as Markdown (tables, lists, emphasis), the cited
      quotes highlighted inside them.
- [x] Answer rendering: a `layout` per claim in the answer schema
      (`sentence`, `paragraph`, `bullet`, `step`) and `**bold**` for the
      value asked for; the UI sets paragraphs, bulleted lists and numbered
      steps, the first chip tied to the claim's last word. With it, fuller
      answers (the direct answer, then the details and every matching case):
      DMS Correct 0.79 → 0.92, one run each
      ([docs/eval-plan.md](docs/eval-plan.md)).
- [x] Fuller answers: three runs on `dms2` (Correct 0.91 in each), one on
      SDS and the private set (no key facts there yet; see eval-plan).
- [x] Citations the model writes into a claim's text are removed
      (`lancy.answer.clean_text`, also when a stored answer is shown):
      parentheses of handles or quotes, a quote followed by a bracketed
      handle (`"…" [S6]`), bracketed handles, and the JSON syntax that came
      with them once (`"}, {`, 1 of 4,289 answers). The citations carry them.
- [x] The citation viewer, P0 (`/view/{answer}`): PDFs with each passage's
      boxes and the quotes marked, the answer's citations beside them;
      chunks carry `boxes` (`lancy.parsing.boxes`); originals served by
      `GET /api/v1/kbs/{kb}/file` (pushed: intake folder; corpus:
      `CORPUS_ROOT`). Existing KBs: `python -m lancy.boxes --kb <kb>`
      (from the parse cache, no parsing or embedding).
- [x] Boxes and item references for `wb-all` (on the Spark, from its copy
      of the backend: `python -m lancy.boxes --kb wb-all` with `CORPUS_ROOT`
      at the corpus).
- [x] Citation viewer P1: DOCX, XLSX and emails with their attachments as
      Docling parsed them, the passage's items framed and quotes marked;
      PDFs switch between pages and the parsed view (`GET
      /api/v1/kbs/{kb}/parsed`, from the parse cache only).
- [x] Citation viewer: a text layer over PDF pages (pdf.js's `TextLayer`),
      so text can be selected and copied; sized by `--total-scale-factor`
      as the page's width follows the column.
- [x] DOCX in the viewer's parsed view (8D-2026-010): a paragraph split
      into three around a formatted word, a table's header row repeated as
      loose paragraphs after the table. Both are how Docling stores the
      document (an inline group of texts; the bold cell texts kept below the
      table), not lost text: the chunks hold the sentence whole (a line
      break around the bold word) and the table once, so retrieval does not
      pay for it. `lancy.structure` now shows an inline group as one block
      (its `refs` the group's texts) and leaves out what sits below a table
      and empty texts; every chunk's items of `dms2-all` and `sds-all` still
      map to a block.
- [ ] Production: the API host reads the ingest's parse cache
      (`PARSE_CACHE_DIR`) for the viewer's parsed view; share it with the
      worker's in the deployment.
- [ ] Citation viewer: when several claims cite one passage, all its
      quotes are marked at once; the selected claim's quote alone could be
      the stronger mark.
- [x] Admin screens (`/admin`): KBs with their groups, reranker
      instruction (the deployment's shown when the KB has none) and service
      tokens; accounts; the event log; the directory settings.
- [x] Admin: password reset for local accounts (`PUT
      /api/v1/admin/users/{id}/password`, at least 12 characters, the
      account's sessions end) and KB deletion (`DELETE /api/v1/admin/kbs/{kb}`,
      `lancy.kbs.delete`: chunks, registry entry, groups, token grants,
      intake records and pushed files, batch jobs; conversations and answer
      records stay as the audit trail; refused while an ingest or batch job
      on the KB is queued or running; confirmed by typing the KB's name).
      Both logged as event kind `admin`.
- [ ] A KB created again under a deleted KB's name shows the old KB's
      conversations to their owners again, if the new KB's groups let them
      read it (they are kept for the audit trail).
- [x] Documents per KB in the admin: pushed versions with state and error,
      documents loaded by the corpus ingest (`GET /api/v1/kbs/{kb}/indexed`),
      upload by hand through the intake with the job followed, set invalid
      or valid, delete.
- [x] Explorer (`/explore`, every user on the KBs they read): retrieval
      probe, chunk browser.
- [x] Statistics in the admin (`lancy.usage`, `GET /api/v1/admin/stats`),
      generation speed under each answer, the LLM-debug switch (`lancy.debug`).
- [x] KB analytics as in 0.x: the Explorer's Statistics tab (every user, on
      the KBs they read): documents, chunks, token sizes, short and
      over-long chunks, the token histogram and chunks per document as
      charts (each also as a table), the longest chunks.
- [ ] Chunk browser: the parent tree (needs the chunks' parent pointers).
- [x] Chunk browser by document: found by part of the file name, with
      chunk counts and token sizes; a document's chunks with a size chart.
      Browsing a whole KB's chunks is gone, and with it the paging limit of
      10,000 hits.
- [ ] Answer feedback (thumbs): left out for now.
- [x] Limit failed logins (see KBs and permissions); the login page says
      how long to wait.
- [ ] Multi-arch image for the frontend, with the backend's (planned:
      build-vs-use, "Production layout").

## Parsing and chunking

- [x] pypdfium2 5.14 → 5.15, with vLLM 0.35 and OpenSearch 3.10.1: measured
      (docs/eval-plan.md), kept. The PDF library's version is part of the
      parse cache key and the ingest profile, so its upgrade parses PDFs
      again and makes their indexed versions stale.
- [ ] Formats at least at Lancy 0.x's level (feature parity):
  - [x] MD: Docling's Markdown backend; headings become the chunks'
        heading path, tables stay tables, text unescaped
        (`test_markdown_keeps_its_structure_and_text_files_in_latin_1_are_read`).
  - [x] TXT: read as Markdown, as Lancy 0.x did (Docling detects a `.txt`
        as Markdown); a file that is not UTF-8 is decoded as cp1252 by
        Docling's backend, a superset of Latin-1 for text, so no fallback of
        our own. Single line breaks join, as in Markdown. UTF-16 text files
        (Windows "Unicode") are not decoded; none seen so far.
  - [ ] EPUB: Lancy 0.x ingested it (MarkItDown); Docling 2.145 lists EPUB as
        an input format. Check it on a sample before adding it.
  - [ ] Legacy `.doc` and `.xls` are not supported (decided): skipped at
        ingest, and the ingest report and intake records list every skipped
        file with its reason, so the pushing side sees what was not taken.
  - [ ] Images as documents (PNG, JPG): Lancy 0.x captioned them; in 1.0 with
        image captioning (P1). When captioning is built: Lancy 0.x skipped images
        under 100,000 px² (a 68k px² logo out, a 145k px² diagram in),
        captioned identical images once and filtered low-value captions;
        calibrate those again on the DMS corpus's defect photos.
- [ ] Docling standard pipeline for every format: PDF with text layer, DOCX,
      XLSX, EML. It provides the structure (sections, tables, lists) and per
      element the page and bounding box the citation viewer needs.
- [ ] Table serializer of our own, built from Docling's cell data rather than
      its Markdown export (the source of Lancy 0.x's padding and duplicated
      merged cells): header row repeated when a table is split, full-width rows
      promoted to headings.
- [ ] Chunking with Docling's `HybridChunker`: chunks follow the structure,
      carry their heading path and a pointer to the parent section. In place
      (`backend/src/lancy/parsing.py`, 1024 tokens, tables as compact Markdown
      via a serializer provider, table header repeated on split) except the
      parent pointer.
- [x] Parse cache: Docling's lossless JSON per file content and Docling
      version (`PARSE_CACHE_DIR`), so a chunking or indexing change re-chunks
      and re-embeds without re-parsing.
- [ ] Parser comparison for hard PDFs (tables, scans, rotated slides), scored by
      the golden sets' `table` questions: first Docling standard vs Docling's
      VLM pipeline; PaddleOCR-VL only if both fail. Tool:
      `eval/parser_compare.py` (golden quotes kept in the Markdown and inside
      one chunk, per setup, on the PDFs behind `table` and `exact_id`
      questions). Measured with Docling 2.145 on the Spark:
  - standard pipeline with TableFormer v1 (default), TableFormer v2, and v1
    without cell matching: equal on the synthetic corpora (SDS 28–29 of 30
    quotes, DMS 19 of 20; the misses are the scanned certificate and one
    table row). On the three private table PDFs: 6, 6 and 7 of 9. None keeps
    all three ISO 27001 quotes; each setup keeps a different one, so the
    loss sits in placing text-layer words into cells, which all three share.
  - Granite Vision 4.1 (4B) for table regions: minutes per document at full
    GPU load (466 s for the ISO document); it generates every cell as text.
    Dropped: too slow to parse a corpus with, and stopped before scoring.
  - granite-docling-258M (VLM pipeline, whole page): 2 of 9 on the private
    table PDFs, 0 of 30 on SDS (output "## " after 72 s per sheet). Dropped.
  - PaddleOCR-VL (0.9B, on vLLM) reading each table region Docling's layout
    found (`eval/ocr_probe.py tables`, prompt `Table Recognition:`, crop
    from the page rendered at scale 2), the rest of the document as Docling
    read it: **8 of 9**, all three ISO 27001 quotes. 0.5–7.6 s per table,
    median 2.3 s on the ISO document's 20 tables, plus about 19 s warm-up
    after the instance starts; 62 s for the three documents (standard
    pipeline: 18 s). About 9 GB on the Spark (1.8 GiB weights, 2 GiB KV
    cache). Its own layout pipeline (PaddlePaddle) has no ARM64 GPU wheel;
    Docling's layout stays.
  - LightOnOCR-2 (1B, on vLLM), whole pages (`ocr_probe.py pages`): 9 of 9,
    including one running-text quote every Docling setup misses (wb-018).
    9–12 s per page, 361 s for the three documents. Page-level Markdown
    carries no per-element boxes, which the citation viewer needs.
  - wb-018 is not a table and not a damaged text layer: the PDF's text layer
    holds `160‘000` (U+2018), pdfplumber reads it correctly, Docling's
    default PDF backend (docling-parse v4) decodes the glyph as `Ô` (U+00D4).
    Docling's pypdfium2 backend reads `160 ' 000` (right character, stray
    spaces). Switching the backend changes the text of every PDF: measure it
    on all golden sets, and see the ingest check for unusual glyphs inside
    numbers. The backend is a setting (`PDF_BACKEND`). SDS and DMS measured
    (equal, one SDS question lower at reranked R@5, on the 48-question DMS
    set). Private set, both with the character clean-up and TableFormer:
    reranked R@10 0.88 → 0.94, nDCG@10 0.84 → 0.89, wb-018 found; U+FFFD in
    the parsed text 1,733 → 33, chunks 28,246 → 31,013.
  - [x] Combined run: pypdfium2 + table reader + clean-up on all three sets
    (docs/eval-plan.md): private reranked R@10 0.97 (0.88 with the defaults),
    DMS equal, SDS one question lower at reranked R@5.
  - [x] Defaults (decided 2026-11-04): pypdfium2 and the table reader, with
    the clean-up; development and the eval run with them. The table reader
    needs the PaddleOCR-VL instance at every ingest (`vllm-ocr`, started with
    the Spark stack) and a place in the production GPU budget.
  - The VLM reader changes spellings the text layer has right: "gemäss" came
    back as "gemäßs" in a DMS table. Solved in the table reader: words come
    from the text layer where they differ; no ß left in the DMS tables.
  - [x] Table reader inside the standard pipeline (`lancy.tables`,
    `TABLE_VLM`, vLLM service `vllm-ocr`): Docling's table-structure plugin
    point, PaddleOCR-VL per table region, words from the text layer, boxes
    from the layout model. Scores in
    [docs/eval-plan.md](docs/eval-plan.md): private set reranked R@10 0.88 →
    0.94, nDCG@10 0.84 → 0.90; SDS and DMS unchanged.
  - [ ] Default on: decided by the production GPU budget (the reader does not
    fit next to both 4B models in bf16; see the Threadripper GPU type above).
  - [ ] Table reader loops: 48 of 1,920 private tables (25 files) run to the
    output limit and keep TableFormer's cells; retrieval is not affected,
    the time is (about a third of the 54 min the reader adds). By pattern,
    in the 42 that loop again when re-read: tables of contents with dot
    leaders (14, Docling's `document_index` regions, which it sends to the
    table model too), merged cells repeated (`lcel`/`ucel`, 13; 11 of them
    the same page-header band in one handout), empty cells repeated (6), one
    cell repeated (5), other (4). 8 of the 42 are regions without any
    text-layer words on pages that have one (pictures labelled as tables).
    Candidates: leave `document_index` regions to
    TableFormer (no answers sit in a table of contents); skip regions with no
    text-layer words on a page that has a text layer; a lower output limit
    per word (measured up to about 5 tokens per word, the limit allows 16).
    Each changes the parse: measure time and scores on the private set.
  - [ ] Combined run on the private set: table reader plus character
    clean-up (each measured alone so far).
  - [ ] Whole-page OCR (LightOnOCR) only for pages the ingest checks flag as
    damaged text layer.
- [ ] Chunking strategy comparison: two or three settings (chunk size, table
      handling, with and without parent expansion) on all golden sets; keep the
      best. Chunk size measured on SDS and DMS: 1024 ≈ 2048 > 512 on DMS
      (hybrid min-max R@10 0.88 / 0.88 / 0.84); no effect on SDS. Document
      title in the embedding text helps ranking on both (DMS R@1 0.34 → 0.39,
      SDS 0.39 → 0.61). Default now 1024 tokens with the title embedded;
      private set and cross-heading merging still open.
- [x] Basis for KB statistics: each chunk stores its token count (embedder's
      tokenizer) and length; `GET /api/v1/kbs/{kb}/stats` aggregates in
      OpenSearch: chunks, documents, chunks per document, token percentiles and
      histogram, counts of short (< 32 tokens), over-limit and
      over-reranker-budget chunks, and the longest chunks. SDS: median 51
      tokens, 47 of 320 chunks short; DMS: median 111, max 1022 (tables at the
      limit); none over the reranker budget. Structure, not `max_tokens`, sets
      most chunk sizes.
- [x] Ingest quality checks per document (`lancy.quality`): text in no
      chunk, table cells missing from their table's chunks, single-character
      lines, unusual characters inside numbers, damaged characters (U+FFFD,
      private-use glyphs inside words), empty, oversized and dense chunks.
      Stored on the pushed version (`checks`, with a few samples per check),
      shown as warnings in the admin document list, named in the ingest
      event (warnings only, no text), written to the corpus ingest report;
      `python -m lancy.quality <corpus> --out …` runs them from the parse
      cache. Thresholds set on the private set (eval-plan): 16 of 539
      documents warned.
- [ ] Headings dropped from every chunk: 1,316 in the private set (a heading
      followed directly by another of its level, such as a document title
      before "2 Safety"; the chunker keeps one heading per level). Counted by
      the quality checks, not warned about; part of the heading-level issue
      (see Batch analysis, direct mode).
- [x] Parser upgrade check (`python -m lancy.parser_check`): `snapshot`
      parses and chunks a corpus or a listed sample with the installed
      Docling (chunk text hashes, token sizes, characters, quality warnings,
      failures; no text), `diff` compares two snapshots per document. Run it
      before and after every Docling or docling-core upgrade, on DMS, SDS and
      the private set on the Spark; retrieval changes still go through the
      golden sets.
- [x] Model server upgrade check (`python -m lancy.model_check`):
      `snapshot` embeds and reranks the golden questions' keyword candidates
      in a KB, `diff` compares vectors (cosine), the embedder's and the
      reranker's order, and score drift. Run before and after a vLLM image
      or model revision for the embedder and reranker; at cosine 0.999 or
      above the index stays.
- [x] Per-file limit for PDF conversion: Docling's `document_timeout`
      (`PARSE_TIMEOUT_S`, default 80 min). A file over it fails with Docling's
      `partial_success` status and is not indexed in part. The largest private
      file (63 MB) converts and embeds in about 11 minutes on the Spark.
- [x] Chunk text not HTML-escaped: Docling's Markdown serializer defaults to
      `escape_html`, which indexed "> 13" as "&gt; 13" (20 chunks over SDS and
      DMS). Switched off; on SDS reranked R@10 0.88 → 1.00, DMS unchanged.
      The UI escapes when it renders.
- [ ] Oversized chunks: a chunk of 4,663 characters at the 512-token limit in
      the private corpus; at 1,024 tokens none is over the limit, and one
      private document has a chunk of more than 8 characters per token (the
      quality checks' `dense_chunks`): look at what it holds.

## Regression tests for component quirks

Lancy's code works around behaviour of its components. An upgrade that changes
that behaviour, fix or not, can silently undo a workaround or make it harmful.
Each entry below becomes a test that fails when the behaviour changes, so an
upgrade is checked before it is merged. Offline tests use files from the
synthetic corpora; tests marked (service) need the vLLM instances and run in
the eval environment. Ticked entries are in `backend/tests/`
(`.venv/bin/python -m pytest tests`, offline, seconds; `--service` adds
the tests marked (service), against the Spark's OpenSearch on a throwaway
index). Together with the parser upgrade check (chunk diffs on a
fixed sample, under parsing) and the model server upgrade check (vectors
and rerank scores) they gate every Docling, vLLM and model upgrade.

**Docling**

- [x] `test_haystack_passes_a_json_schema_through_to_vllm` (service): a
      thinking model reasons before the JSON, within the same token limit,
      so the test gives it the room Lancy's requests give
      (`REASONING_TOKENS`), with reasoning on as in production.
- [x] The DOCX backend keeps a table's bold header cells as text items below
      the table and splits a paragraph with a bold word into an inline group
      of texts; `lancy.structure` shows each once. Test:
      `test_docx_formatting_splits_paragraphs_and_repeats_header_cells`.
- [ ] docling-parse renders glyphs of fonts not embedded in the PDF as empty
      boxes in its page images; the table reader crops with pdfium
      (`lancy.tables._crops`). Test: a PDF without embedded fonts (to add to
      the test files), Docling's page image vs pdfium's, non-blank pixels.
- [ ] docling-parse decodes `‘` (U+2018) in `160‘000` as `Ô` and leaves many
      glyphs as U+FFFD (1,733 against 33 with pypdfium2 on the private set).
      Test: a synthetic PDF with typographic quotes inside numbers, text per
      backend.
- [x] The pypdfium2 backend gives text lines only, no word cells
      (`has_words` false); `lancy.tables._layer_words` splits lines. Test:
      `has_words` per backend, and the reconciliation fixes a joined word
      with either.
- [ ] pypdfium2 splits some words ("v erursachen") and dropped a heading
      line on one SDS sheet. Test: the known SDS sheet, expected text.
- [x] The table-structure plugin point: entry point group `docling`,
      attribute `table_structure_engines`, loaded only with
      `allow_external_plugins`; `TableStructureModel`'s constructor and
      `predict_tables` signature. Tests: the plugin registers only with
      external plugins allowed; it reads the three tables of the Rev C blade
      specification (service), none left to TableFormer, cells as in the PDF.
      PaddleOCR-VL writes the range "55–57" with a hyphen; the test pins it.
- [x] `parse_otsl_output` reads PaddleOCR-VL's open-tag OTSL (`<fcel>text`
      without closing tags). Test: a recorded PaddleOCR-VL answer, expected
      grid.
- [ ] Docling sends `document_index` regions (tables of contents) to the
      table model. Test: the region labels on a PDF with a table of contents.
- [x] `MarkdownTableSerializer` escapes HTML by default ("> 13" as "&gt;
      13"); `escape_html=False` is set. Test: chunk text of an SDS sheet
      contains "> 13".
- [ ] HybridChunker's default table serialization is "row, column = value"
      triplets; Lancy passes compact Markdown rows. Test: a table chunk holds
      a quoted row contiguously.
- [x] The email backend lists attachments by name only and parses none of
      them; Lancy converts attachments itself. Test: an EML from the DMS
      corpus, attachment text in the child document. If Docling starts
      parsing attachments, the test shows it and Lancy's code can go.
- [x] Decomposed umlauts and control characters in Docling's output
      (`parsing.clean`). Test: counts on a fixture with both.

**OpenSearch**

- [x] OpenSearch k-NN derived source (on by default) keeps the vector out of
      the stored source; `lancy.intake` updates flags on indexed chunks with
      `update_by_query`, which has to restore it. Test:
      `tests/test_intake.py` (service), chunks flushed before every update.
      One unexplained failure on the live index is under the DMS intake API
      above.
- [x] A terms aggregation on a key of a `flat_object` field (`extra.plant`)
      returns placeholder buckets (`java.lang.Object@…`) for the document's
      other keys; term filters on a key work. `lancy.filters` lists `extra`
      values from the pushed metadata instead. Test:
      `tests/test_filters.py` (service).

**vLLM and the models it serves**

- [x] vLLM rejects an input over `--max-model-len` (HTTP 400) instead of
      truncating it (reranker budget). Test (service): an over-long rerank
      request returns 400. In place.
- [ ] `--kv-cache-memory-bytes` skips profiling, and `--gpu-memory-utilization`
      still gates startup (deployment notes). Checked by the compose health
      checks; no separate test.
- [ ] PaddleOCR-VL: joins words where a cell's text wraps, writes "gemäss"
      as "gemäß", drops letters, loops on near-empty regions and tables of
      contents. Test (service): recorded crops, words reconciled, output
      limit reached only on the known loop crops.
- [ ] Gemma under the JSON schema: answers English and French questions in
      German unless the language is named; reacts to added prompt rules by
      writing fewer claims. Covered by the answer eval (Lang, Correct), run
      on every model or prompt change, three runs per variant.

**Libraries**

- [x] `JinaRanker`: httpx's 5 s default timeout, no status check
      (`VllmRanker` adds both). Test: the subclass raises on HTTP 400 and
      passes its timeout.
- [x] Haystack's `OpenAIChatGenerator` passes a JSON-schema `response_format`
      dict through to vLLM. Test (service): one structured call, with an
      enum value no model writes by itself.
- [x] py3langid names the language of short questions correctly (all 202
      golden questions). Test: the golden questions, offline.
- [x] pyturso: WAL by default, a file the sqlite3 tools open, one connection
      per thread (`threadsafety` 1).
- [x] pyturso fails a concurrent writer at once ("database is locked") unless
      the connection sets `busy_timeout`, which it honours. Test: a held
      write transaction, a second writer refused, then one waiting; and
      `lancy.db.run` from eight threads.
- [x] pyturso locks the database file per process: a second process is refused
      while the first holds a connection. Test: two processes, the second
      refused; when this changes, the worker could open the database itself. Test: write, read from other threads,
      open with `sqlite3`.

**Development environment**

- [ ] `uv add` and `uv sync` without `--extra cpu` install the CUDA torch
      build on the dev machine. Use `uv add --no-sync`, then
      `uv sync --extra cpu`.

## Development environment

Code runs locally with hot reload; the heavy services run on the Spark.

- [x] Docker Compose for the Spark services:
      [deploy/dev/compose.yaml](deploy/dev/compose.yaml) with OpenSearch,
      vllm-embed, vllm-rerank, Langfuse (web, worker, Postgres, ClickHouse,
      Redis, MinIO). These rarely change, so they need no commit-push-pull
      cycle; the folder is copied to a working folder on the Spark.

Spark memory with Gemma at 77.3 GB (about 49 GB available before the stack,
Lancy 0.x backend stopped). Measured as the drop in available memory, all
services idle:

| Service | Measured | Planned |
|---|---|---|
| Qwen3-Embedding-4B (2 GiB KV cache) | ~12 GB | — |
| Qwen3-Reranker-4B (2 GiB KV cache) | ~9 GB | ~10 GB |
| OpenSearch (6 GB heap, 8 GB limit) | ~7 GB | ~8 GB |
| Langfuse, all six containers | ~1 GB idle (limits total ~6 GB) | ~6 GB |
| Total | ~30 GB, ~19 GB left | |

Qwen3-Embedding-8B for the eval needs roughly 8 GB more than the 4B
(~16 GiB of weights); it replaces the 4B instance rather than running beside
it. Docling models (~3 GB) run on the dev machine for the dev corpora.

- [x] vLLM memory on unified memory: `--kv-cache-memory-bytes` sets the KV
      cache in absolute bytes and skips profiling; `--gpu-memory-utilization`
      (fraction of 121.69 GiB) still gates startup, and its default 0.92 fails
      next to Gemma. Both are set per instance (0.09 and 2 GiB); the KV cache
      must hold one request of `--max-model-len` (1.12 GiB for 8192 tokens on
      the 4B). `restart: on-failure:3`, so a config error does not reload the
      weights in a loop.
- [ ] Lancy 0.x backend and the new stack do not run on the Spark at the same
      time.
- [x] Backend and frontend run locally against the Spark services
      (`OPENSEARCH_URL`, vLLM base URLs, Langfuse host in `.env`).
- [x] Docling on the local CPU for the dev corpora (SDS, DMS); the ingest
      worker as a container on the Spark for the private corpus (509 files).
      The worker is the backend image (`backend/Dockerfile`, CUDA torch,
      Docling models baked in) run as the compose service `ingest`; Docling
      runs on the GB10 (about 2.6 GB). The private corpus has 542 files in the
      supported formats (Lancy 0.x indexed 509).
- [ ] Base images and the uv image pinned by digest (now pinned by tag), and
      a multi-arch build (`docker buildx`, `linux/arm64` + `linux/amd64`); the
      image is built on the Spark for arm64 only so far.
- [x] Python version for the dev environments: `.python-version` (3.13) at
      the repo root pins the backend and eval venvs to a uv-managed Python,
      so an OS upgrade of the system Python does not break them. The image
      keeps its own `python:3.13` base.
- [ ] Python 3.14: the backend needs `>=3.12,<3.14`; check whether the
      dependencies run on 3.14 before raising the upper bound.
- [ ] Optional: edit directly on the Spark with VSCodium's "Open Remote – SSH"
      extension (Microsoft's Remote-SSH is not available in VSCodium).

## Eval

- [x] New stack's P0 core scored on all three corpora against the Lancy 0.x
      baselines in [docs/eval-plan.md](docs/eval-plan.md). Hybrid against
      hybrid: above on DMS, mixed on SDS (ranking above, R@5/R@10 below), about
      equal on the private set. With Qwen3 reranking: recall at or above Lancy
      0.x + Gemma reranking on all three, ranking (nDCG@10) below on DMS and
      SDS, equal on the private set.
- [x] Retrieval probe endpoint in the new stack returning ranked passages with
      document and text, so `score.py` reads its runs directly
      (`POST /api/v1/retrieve`, recorded by `eval/run_next.py`).
- [ ] Langfuse tracing of the probe and ingest through Haystack's integration
      (the stack runs; nothing sends traces yet).
- [x] DMS golden set at 150 questions in the taxonomy's shares, over a corpus
      of 72 documents (KB `dms2`), with `key_facts` on every answerable
      question; baselines and the effect on the first 48 questions in
      [docs/eval-plan.md](docs/eval-plan.md). Retrieval and answer changes on
      DMS are measured on `dms2` from now on; `dms` keeps the first corpus for
      the earlier runs.
- [ ] Repeated answer runs: two runs with the same prompt on the same KB
      differ by 0.02 in Correct and miss different questions, so one run
      cannot show a small answer change. Run each answer eval three times
      and report the spread, as planned for the agent loop.
- [ ] Mistral 5 Nano (NemoChonk Nano 95B-A7B, preview) as the LLM, measured
      against Qwen4-35B-A3B. Waits for vLLM to serve it on the GB10 without
      patches: support is in vLLM `main` (vllm#75326), and the sparse
      attention backend still needs SM12x enabled (vllm#75682). A cloud
      scheduled task checks every second day and emails when it is ready.
      About 59 GiB of weights, so it replaces Qwen4 on the Spark rather than
      running beside it. Then:
  - [ ] Serve it in `deploy/llm/` with its own flags (`--tokenizer-mode`,
        `--config-format` and `--load-format mistral`,
        `--reasoning-parser mistral`, `--tool-call-parser mistral`, MTP
        speculative decoding); `LLM_REASONING_EFFORT` takes `low`, `high`,
        `max`, and reasoning cannot be turned off.
  - [ ] Answers on `dms2-all` (three runs, prompt and settings as in the
        Qwen4 runs), batch analysis on `golden/batch.yaml`, and the private
        set; report by question type with the generate time.
  - [ ] JSON-schema output and several tool calls in one turn through the
        `mistral` parsers; the agent loop with it.
  - [ ] Update the tested-models table in
        [docs/deployment/llm-host.md](docs/deployment/llm-host.md#tested-models).
- [ ] `render_dms.py` is not byte-stable: re-rendering writes new MIME
      boundaries and ZIP timestamps for unchanged sources (text unchanged),
      so every render shows all EML, DOCX and XLSX files as modified.
      Unchanged files were restored from git after the corpus extension.

## Master-data entity graph (ADR 0005)

Foundation + Mode 1 (`@` mention scoping, Entity Timeline view, ERP events,
Night Window / Job settings, overnight structured Markdown briefs, Admin
Entities overview, and 3-layer eval suite) are implemented and scored on
`entities-dev` (see [docs/adr/0005-master-data-entity-graph.md](docs/adr/0005-master-data-entity-graph.md)
and [docs/entities-api.md](docs/entities-api.md)). Open follow-ups:

- [ ] **Mode 2 — Agentic entity tools for unscoped questions:** Expose
      read-only `find_entity(query)` and `get_entity_timeline(type, key)` tools
      to `lancy.agent` so unscoped questions (without an explicit `@` chip,
      such as *"Welche Kunden haben ein Problem mit Beschichtungen?"* or
      *"Was war bei M47119 los?"*) can discover entities, pull ERP events and
      briefs, and narrow follow-up searches automatically. Measure lift on
      `eval/golden/entities.yaml` (`--no-entity-scope`) plus a new cross-entity
      eval slice.
- [ ] **Customer-level brief roll-up across child projects:** When summarizing
      a customer entity (e.g. `customer:C-1040`), include the latest status /
      key briefs of child projects linked via `FOR_CUSTOMER` (strictly within
      the same KB), so project-only documents (like `VR-2026-006`, which names
      `M47119` but not `Helvetia MedTech`) roll up accurately into the
      customer's current status.
- [ ] **One-click "Re-link KB" after changing metadata-to-entity mappings:**
      Saving a new `metadata_fields` mapping under Administration → Knowledge
      bases → Filters applies to future ingests and entity syncs; add an
      explicit action to queue retroactive re-linking for existing documents in
      that KB without waiting for the next ERP push.
- [ ] **Optional LLM-assisted regex mode in the Entity Type editor:** Keep the
      instant deterministic example-to-regex generator as default, and add an
      optional *"Suggest with AI"* button for complex irregular key formats
      (e.g. optional revision suffixes or conditional segments).
- [ ] **Direct CRUD for individual entities & ERP events in `/admin/entities`:**
      Today entity types can be created/edited/deleted and entities can be
      deactivated/reactivated/purged in the UI, while individual entity records,
      aliases, relations, and ERP events are managed via the push API.
- [ ] **Non-Latin / truncation hygiene check in `eval/score_entity_briefs.py`:**
      Add an automated check flagging any stray boundary truncation or CJK
      artifact at `maxLength` boundaries in Layer 3 brief scoring.
- [ ] **ERP amounts in answers:** `entities.context_documents` passes the LLM
      each ERP event's text, not its quantity and value fields, so questions on
      order values or units per year cannot be answered. Proposed: the last two
      years with every event and its amounts, each earlier year as one summary
      line (orders, quantities, documents, and sales when shown), as the timeline shows them
      (`entities.years`). Score `eval/golden/entities.yaml` before and after,
      with new questions on yearly sales and on details of earlier years, which
      the summary no longer states.
- [ ] **Sales figures by group:** the switch under Administration → Entities
      shows them to every reader or to none. If some should see them, allow
      groups; answers and per-KB briefs are then the hard part, since a brief
      is written once for all readers.
- [ ] **External ERP links:** objects and ERP events open in the ERP, by a URL
      pushed through the API or one generated from a template per entity type
      or event category and an ID field. A pushed URL wins over the template.
- [ ] **Actions on timeline items:** make the cards clickable, or give them
      buttons. To decide: what they lead to (document viewer, ERP link, a
      question about the item) and what choosing an event on the track does
      beyond highlighting its order.
