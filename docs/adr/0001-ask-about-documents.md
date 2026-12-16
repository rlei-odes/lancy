# ADR 0001: Ask about chosen documents

Status: accepted, first iteration built (15.12.2026). The document search v2
item in [BACKLOG.md](../../BACKLOG.md).

## Context

The document search lists the documents that match a search. The next step
people expect is to ask about the documents they found: "what does this SOP
say about the re-measurement", "compare these two revisions", "summarise this
8D report". Today a question always searches the whole knowledge base and
answers from the 10 best passages after reranking (`ANSWER_PASSAGES`), so it
cannot be pointed at chosen documents.

What the stack already offers:

- **Batch analysis reads whole documents** (`lancy.analysis`). It counts the
  prompt with the model's own tokenizer (vLLM's `/tokenize`), never truncates
  a document, and handles one that is too long in one of two ways. Typed
  questions are read in consecutive parts and the part answers combined by
  one more call; a document needing more than `ANALYSIS_MAX_PARTS` (8) parts
  is skipped. A free instruction (direct mode) is never read in parts and is
  skipped when the document does not fit.
- **Answers cite chunks** (`S1`, `S2`, …) and every quote is checked against
  its chunk. Whole documents given as their chunks keep that unchanged.
- **Filters sit inside both sub-queries** of the hybrid search
  (`lancy.filters`), so a clause on `doc` restricts the search, the reranker
  and the agent's searches to chosen documents with no new search code.
- **A conversation keeps what it started with** (its KB and metadata filter).
- **The answer prompt puts the sources before the conversation**
  (`answer.FOLLOWUP_TEMPLATE`), so turns over the same sources share a prompt
  prefix, and vLLM's prefix caching (on in `deploy/llm/`) reuses it.
- **The LLM server** (Qwen4 on the Spark): context 262,144 tokens, at most 8
  requests at once (`--max-num-seqs`), a KV cache of about 3.6 million tokens
  (fp8, about 13 full-length requests), output about 52 tokens/s, room for
  the answer `ANSWER_MAX_TOKENS` (24,576; thinking counts against it).

Lancy 0.x had this feature as "Expand context": the picked documents' chunks
replaced retrieval. Its budget was an estimate (60 % of the context at 3.5
characters per token); over budget it read the documents in passes, one
partial answer per pass, merged in rounds, then a final streamed answer, with
merge prompts that had to keep every citation id intact. A selection over the
budget had at first blocked the question.

## Decision

### A conversation can be scoped to documents

A conversation can start with a **document scope**: chosen documents of its
KB, at most 10 (`MAX_SCOPE_DOCUMENTS`). More documents than that are a batch
analysis, not a chat. The scope is fixed with the conversation,
as its KB and filter are, and every turn of it, follow-ups included, is
answered from those documents only. It is stored as the documents' `doc`
values in a new conversation column (`documents`, JSON), next to `filters`.

A scope replaces the metadata filter: a document chosen by name need not
match a filter, so a scoped conversation has no filter.

The scope names versions. A pushed version's `doc` is unique per version
(`doc_id/revision/version/file`, `intake.doc_path`), so a scope reads exactly
what the person chose, and the answer records stay traceable to those
versions. A chosen version is read whatever its status: superseded or invalid
since, it is still read, and marked as answers mark such passages today. A
document deleted since drops out of the scope; a turn with none left is
refused with a message saying so.

The scope's documents must belong to the conversation's KB; that is checked
when the conversation is created, and every search and lookup stays under
the KB filter as now.

### Each turn reads the scope whole when it fits, else searches it

Per turn, the answer reads the scope in one of two ways, chosen by its size:

- **Read in full** when the whole scope fits the reading budget: every chunk
  of the documents, in reading order (as `analysis.document_text` gives
  them), is the answer's sources. No search, no reranking, no agent.
  "The documents do not say" then means exactly that.
- **Search the scope** otherwise: the answer pipeline as today, with a `doc`
  clause in both sub-queries, so the hybrid search, the reranker and the
  agent see only the scope's chunks. This works for documents of any length.

The scope is read one way per turn, as a whole: in full when all of it fits,
else searched. The answer says which: a field in the answer record
(`reading`: `full` or `passages`), the status line ("3 documents read in full
· 41k tokens", or the pool as now), and, when the scope was too long, a note
above the answer that it comes from the best passages of the documents, not
from all of their text.

A document is never truncated to fit, for the reason batch analysis gives: an
answer from part of a document reads as an answer from all of it.

Both ways give the same answer: claims with citations, each quote checked
against its chunk, laid out as sentences, paragraphs, lists or steps as
today. The answer is not rewritten by a second call into free prose: that
would detach the claims from the chunks they cite, lose the quote check, and
add a generation to the wait. What differs between the two is how much the
model has read, and the answer says so.

The chat does not read in parts and combine. A chat answer waits on its
reading: with each part a call of its own, a combining call after them and
the answer at the end, a long scope would take minutes before the first claim
(0.x's 13-pass example). Most questions about a long document are answered by
a few of its passages, which the scoped search finds in seconds. Citations
and quote checks would also have to survive the combining. Batch analysis
keeps its parts mode, where completeness per document is the point.

### The budget is counted, and below the model's context

The reading budget is counted, not estimated: the assembled prompt (system
prompt, documents, conversation, question) is measured with `/tokenize`, as
`lancy.analysis` does. The scope is read in full when the prompt stays within

    min(DOCUMENT_READ_TOKENS, model context − DOCUMENT_ANSWER_MAX_TOKENS)

A full reading has its own room for the answer, `DOCUMENT_ANSWER_MAX_TOKENS`:
an answer over whole documents (a summary, a comparison) runs longer than one
over ten passages.

`DOCUMENT_READ_TOKENS` is a setting below the model's context, because one
request near the full context holds about a fourteenth of the KV cache, and
both the time before the first claim (prefill) and answer accuracy get worse
with length. Its default comes from a measurement (open question 1). Like the
other model settings it is configuration only: a larger LLM host raises it,
with no other code path.

For the composer, before the first question, the size is estimated from the
chunks' stored token counts (`tokens`, counted at ingest with the embedder's
tokenizer, not the LLM's) with a margin of 10 % and the prompt around the
documents, so the person sees whether the scope will be read in full. The
turn itself counts exactly.

### Follow-ups reuse the read documents

In a scope read in full, the documents block comes first and stays the same
from turn to turn, so a follow-up's prompt starts with the previous turn's
prefix and vLLM's prefix cache serves most of its prefill. The answer pipeline
keeps that order (sources, then conversation, then question). A follow-up in
a searched scope works as follow-ups do today, its searches bound to the
scope.

### Where it starts

- In the search results, each card gets a checkbox; with documents checked, a
  bar offers "Ask about these documents" (German: "Fragen zu diesen
  Dokumenten").
- In the search's side panel, the selected document offers "Ask about this
  document".
- In an answer's documents panel, each document offers it too, as an icon
  beside the DMS and viewer links in the document's header: the passages
  below it keep their density.
- Either starts a new Ask inquiry with the scope. The composer shows it as a
  locked chip ("3 documents", listing them on click) in place of the filter
  button, the estimate below it ("read in full, ~41k tokens" or "too long to
  read in full: answers from the best passages"), and hides the agent option
  while the scope will be read in full.

### API and records

- `POST /api/v1/conversations` takes `documents` (a list of `doc`); the
  conversation's responses return it. A scope and `filters` are exclusive.
- A size estimate for the composer: per document, its chunks' summed
  `tokens`, and the budget (one call for the selection).
- The answer record keeps `reading`, and the measured prompt length when read
  in full; usage statistics count scoped turns by reading.

### Measured before it ships

As every retrieval change is: golden questions asked with their evidence
documents as the scope, read in full against searched, scored with
`score_answers.py` (correct, complete, abstain) per question type; time to the
first claim and total time by prompt length (25k, 50k, 100k, 200k tokens);
and the follow-up's time with the prefix cache.

## Consequences

- A question can be pointed at documents, and small scopes are answered from
  everything in them, which a top-10 retrieval cannot promise.
- No scope is too large to ask about; a large one is searched, and the answer
  says so.
- The `doc` clause and the full reading reuse existing pieces (filters,
  `document_text`, the answer prompt and quote check); new are the scope on the
  conversation, the choice per turn, the estimate, and the UI.
- Full readings are long requests on a shared LLM: several at once queue
  behind `--max-num-seqs` and fill the KV cache (open question 2).
- Searches still have no history, so a scoped conversation cannot link back
  to the search it came from; the conversation keeps the scope itself.

## Open questions

To be answered by measuring the first iteration:

1. **`DOCUMENT_READ_TOKENS`** (default 100,000). Prefill on the Spark is
   measured: about 4,200 tokens per second, linear from 23k to 100k tokens
   (5.8 s to 23.4 s before the first token), 0.3 to 0.5 s with the prefix
   cached, so a follow-up over the same documents starts at once. On the
   golden sets, scoped to each question's evidence documents and read in
   full (prompts up to 13k tokens), answers were as correct as unscoped ones
   or better, every citation on a chosen document (docs/eval-plan.md).
   Answer quality at 50k to 200k tokens is not measured yet. Together they decide the default, and whether
   the composer should warn about the wait above some size.
2. **Concurrency.** Several people reading 100k-token scopes at once share 8
   request slots and one KV cache with every other answer. Is a per-user
   limit on concurrent full readings needed, or a lower budget while the
   server is busy?
3. **Mixed scopes.** One long document among short ones turns the whole scope
   into a search. Reading the short ones in full and searching the long one
   is possible, but harder to explain and to cite. Worth it?

Settled, for later:

- **The first iteration does not** show its waiting time, warn before a long
  read, or offer a superseded document's current version.

- **Revisions:** a scope pins versions and does not follow new revisions. A
  superseded document chosen (only possible with "Include superseded") could
  get a hint offering its current version; rare, not in the first iteration.
- **Reading everything of a scope that does not fit**, and more than 10
  documents, go to batch analysis: "Analyse these documents" from the search,
  in direct mode by default (BACKLOG.md).
