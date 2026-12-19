"""Document scope: a conversation answered from chosen documents of its KB
alone (docs/adr/0001-ask-about-documents.md).

Each turn reads the scope in one of two ways. When the answer's prompt with
every chunk of the documents, in reading order, stays within the reading
budget, those chunks are the answer's sources: read in full, no search. Else
the scope is searched: the answer pipeline as always, with the documents as a
filter in both sub-queries. A document is never cut to fit. The prompt is
counted with the model's own tokenizer (`analysis.count_tokens`), as batch
analysis counts it.

The composer's estimate, before the first question, adds up the chunks'
stored token counts (the embedder's tokenizer, counted at ingest) with a
margin, so it can tell whether the scope will be read in full without
reading it.
"""

from haystack import Document
from haystack.dataclasses import ChatMessage
from opensearchpy import AsyncOpenSearch

from lancy import analysis, answer, search
from lancy.config import settings

# Documents in one scope, at most; more are a batch analysis.
MAX_DOCUMENTS = 10
# The estimate's margin over the stored token counts: they come from the
# embedder's tokenizer, not the LLM's.
ESTIMATE_MARGIN = 1.10
# Tokens of a source block around its text (tags, handle, document name), estimated.
SOURCE_OVERHEAD = 30
# Chunks of one document read, at most; well above the largest in the corpora.
MAX_CHUNKS = 10_000


def clause(documents: list[str]) -> dict:
    """The filter clause that keeps a search inside the scope."""
    return {"terms": {"doc": documents}}


async def chunks(os_client: AsyncOpenSearch, index: str, kb: str, documents: list[str]) -> list[Document]:
    """Every chunk of the documents, document by document in the scope's
    order, each in reading order (an email's attachments after its body),
    superseded and invalid versions included: the scope names them. Scores
    are not meaningful (0)."""
    out: list[Document] = []
    for doc in documents:
        body = {
            "size": MAX_CHUNKS,
            "_source": {"excludes": search.HIDDEN},
            "query": {"bool": {"filter": [{"term": {"kb": kb}}, {"term": {"doc": doc}}]}},
            "sort": [{"part": "asc"}, {"chunk_index": "asc"}],
        }
        out += [Document(id=d.id, content=d.content, meta=d.meta, score=0.0)
                for d in search._documents(await os_client.search(index=index, body=body))]
    return out


def _messages(messages: list[ChatMessage]) -> list[dict]:
    return [{"role": m.role.value, "content": m.text} for m in messages]


async def budget(context: int | None = None) -> int:
    """The longest prompt read in full: `DOCUMENT_READ_TOKENS`, or less when the
    model's context would not leave the answer its room."""
    s = settings()
    if context is None:
        _, context = await analysis.count_tokens([{"role": "user", "content": ""}])
    return max(0, min(s.document_read_tokens, context - s.document_answer_max_tokens))


async def fits(question: str, documents: list[Document], conversation: str | None, lang: str) -> tuple[bool, int]:
    """Whether the answer's prompt with these chunks as its sources stays
    within the budget, and its length in the model's tokens."""
    count, context = await analysis.count_tokens(_messages(answer.prompt(question, documents, conversation, lang)))
    return count <= await budget(context=context), count


async def estimate(os_client: AsyncOpenSearch, index: str, kb: str, documents: list[str]) -> dict:
    """The scope's size before a question: per document its chunks' stored
    token counts, the whole as the prompt would be (with the margin and the
    prompt around the sources), the budget, and whether it would be read in
    full: {documents: [{doc, tokens, chunks}], tokens, budget, fits}."""
    body = {
        "size": 0,
        "query": {"bool": {"filter": [{"term": {"kb": kb}}, clause(documents)]}},
        "aggs": {"docs": {"terms": {"field": "doc", "size": MAX_DOCUMENTS}, "aggs": {"tokens": {"sum": {"field": "tokens"}}}}},
    }
    buckets = {b["key"]: b for b in (await os_client.search(index=index, body=body))["aggregations"]["docs"]["buckets"]}
    per_doc = [{"doc": d, "tokens": int(buckets[d]["tokens"]["value"]) if d in buckets else 0,
                "chunks": buckets[d]["doc_count"] if d in buckets else 0} for d in documents]
    around, context = await analysis.count_tokens(_messages(answer.prompt("", [], None, "en")))
    tokens = round(sum(d["tokens"] + d["chunks"] * SOURCE_OVERHEAD for d in per_doc) * ESTIMATE_MARGIN) + around
    limit = await budget(context=context)
    return {"documents": per_doc, "tokens": tokens, "budget": limit, "fits": tokens <= limit}
