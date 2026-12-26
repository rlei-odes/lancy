"""Answering a question: retrieve and rerank (or, with the agent or in a
follow-up, gather), let the LLM write the claims (lancy.answer), and record
the answer (lancy.records). Also the shape an answer takes in the API, live
and as stored, which the chat routes and the answer records share."""

import asyncio
import dataclasses
import logging
import time
from typing import Literal

import httpx
import openai
import opensearchpy
from haystack import Document
from pydantic import BaseModel

from lancy import (
    agent,
    answer,
    auth,
    clients,
    debug,
    entities,
    filters,
    kbs,
    language,
    llm_settings,
    open_answer,
    records,
    retrieval_settings,
    scope,
    search,
)
from lancy.config import settings

logger = logging.getLogger("lancy.answering")


class OtherDocument(BaseModel):
    """Another document holding the same passage (the same file under
    another document ID): shown once, with these named."""
    doc: str
    doc_title: str | None = None
    doc_id: str | None = None
    revision: str | None = None
    version: str | None = None


class Passage(BaseModel):
    id: str
    doc: str
    attachment: str | None
    page_start: int | None
    page_end: int | None
    headings: list[str]
    score: float
    text: str
    # Pushed documents only (lancy.intake): the DMS identity of the version,
    # and whether it is superseded or invalid (shown only when asked for).
    doc_id: str | None = None
    revision: str | None = None
    version: str | None = None
    superseded: bool = False
    invalid: bool = False
    # The document in the DMS, when the push named one (metadata `external_url`).
    external_url: str | None = None
    # Other documents with the same passage (search.collapse).
    also_in: list[OtherDocument] = []


class RetrieveResponse(BaseModel):
    passages: list[Passage]
    # Wall time per step: embed, search, rerank (0 without reranking).
    timings_ms: dict[str, float]


async def retrieve(
    query: str,
    kb: str,
    top_k: int,
    rerank: bool,
    search_pipeline: str | None = None,
    title_boost: float | None = None,
    rerank_candidates: int | None = None,
    include_superseded: bool = False,
    metadata: filters.Filters | None = None,
    explain: bool = False,
    documents: list[str] | None = None,
    entity_refs: list[dict] | None = None,
    include_entity_mentions: bool = False,
) -> tuple[list[Document], dict[str, float]]:
    """Hybrid search under the metadata filter (checked by the caller),
    identical passages of different documents collapsed into one
    (`search.collapse`), then the cross-encoder if `rerank`; returns the
    passages and the wall time per step (embed, search, rerank) in ms. Each
    passage keeps its place and score from the hybrid search (`fused_rank`,
    `fused_score`) and how many passages it was ranked among (`candidates`:
    with `rerank`, the reranker's pool); `explain` adds the search's details
    (`search.HybridRetriever`). `documents`: a document scope, searched alone.
    `entity_refs`: master-data entity scope (ADR 0005)."""
    s = settings()
    t0 = time.perf_counter()
    embedding = (await clients.embedder.run_async(text=query))["embedding"]
    t1 = time.perf_counter()
    retriever = search.HybridRetriever(clients.os_client, s.index, search_pipeline or s.search_pipeline)
    # The reranker's pool: the request's (the eval's), else the admin's setting.
    pool = rerank_candidates or (await asyncio.to_thread(retrieval_settings.current)).rerank_candidates
    extra_clauses = (
        filters.clauses(metadata or {})
        + ([scope.clause(documents)] if documents else [])
        + ([entities.filter_clause(entity_refs, include_entity_mentions)] if entity_refs else [])
    )
    documents = (
        await retriever.run_async(
            query=query,
            query_embedding=embedding,
            kbs=[kb],
            top_k=max(top_k, pool) if rerank else top_k,
            title_boost=s.title_boost if title_boost is None else title_boost,
            include_superseded=include_superseded,
            filters=extra_clauses,
            explain=explain,
        )
    )["documents"]
    # One file pushed under several document IDs: its passages once.
    documents = search.collapse(documents)
    documents = [
        dataclasses.replace(d, meta=d.meta | {"fused_rank": i, "fused_score": d.score, "candidates": len(documents)})
        for i, d in enumerate(documents, 1)
    ]
    t2 = time.perf_counter()
    if rerank and documents:
        instruction = await asyncio.to_thread(kbs.rerank_instruction, kb)
        documents = await clients.ranker.rerank(query, documents, top_k, instruction)
    t3 = time.perf_counter()
    timings = {"embed": t1 - t0, "search": t2 - t1, "rerank": t3 - t2}
    return documents, {k: round(v * 1000, 1) for k, v in timings.items()}


def passage(d: Document) -> Passage:
    return Passage(
        id=d.id,
        doc=d.meta["doc"],
        attachment=d.meta.get("attachment"),
        page_start=d.meta.get("page_start"),
        page_end=d.meta.get("page_end"),
        headings=d.meta.get("headings") or [],
        score=d.score,
        text=d.content,
        doc_id=d.meta.get("doc_id"),
        revision=d.meta.get("revision"),
        version=d.meta.get("version"),
        superseded=bool(d.meta.get("superseded")),
        invalid=bool(d.meta.get("invalid")),
        external_url=d.meta.get("external_url"),
        also_in=d.meta.get("also_in") or [],
    )


class Source(Passage):
    handle: str


class CitationOut(BaseModel):
    source: str  # handle of a source in `sources`
    quote: str
    # The quote's letters and digits occur in the cited passage, in order
    # (see lancy.answer.quote_found).
    quote_found: bool
    # The cited passage is from a superseded or invalid document version.
    superseded: bool = False
    invalid: bool = False


class ClaimOut(BaseModel):
    text: str  # may hold **bold**
    citations: list[CitationOut]
    # How the claim is set: continuing the paragraph, starting one, a list
    # item, a numbered step (lancy.answer.LAYOUTS).
    layout: Literal["sentence", "paragraph", "bullet", "step"] = "sentence"


class StepOut(BaseModel):
    """One search of the answer: the question's own, or one the agent issued;
    in a follow-up, first the previous turn's passages (`by` "conversation",
    no query); in a document scope read in full, its documents' chunks
    (`by` "documents", no query, no search)."""
    query: str
    by: Literal["question", "agent", "conversation", "documents"]
    passages: list[str]  # handles in `sources`, best first
    new: int  # passages not found by an earlier step
    ms: float
    # The passages the search ranked these among: the reranker's pool. None
    # for the conversation's passages, and in records from before it was kept.
    candidates: int | None = None


class AnswerResponse(BaseModel):
    # ID of the answer record (`GET /api/v1/answers/{id}`).
    answer_id: str
    question: str
    # "failed": the answer did not complete (see `error`); "stopped": the
    # user stopped it, the claims written until then kept.
    status: Literal["answered", "partial", "insufficient_evidence", "failed", "stopped"]
    # ISO 639-1 code of the question; the claims are written in it.
    language: str
    claims: list[ClaimOut]
    missing: str
    # Every passage the model was shown, by handle, in rank order (with the
    # agent: in the order found).
    sources: list[Source]
    # The searches behind the sources; one without the agent.
    steps: list[StepOut]
    # In a document scope: its documents read whole ("full") or searched
    # ("passages"); null outside a scope.
    reading: Literal["full", "passages"] | None = None
    # The thinking level chosen for the answer; null: the deployment's default.
    thinking: str | None = None
    # Superseded and invalid versions were searched too (always in a document scope).
    include_superseded: bool = False
    # "open": an open follow-up (lancy.open_answer), its text in `markdown`
    # (citing sources by handle), no claims, no quote check; with the handles
    # it named that it was not given, removed.
    form: Literal["claims", "open"] = "claims"
    markdown: str | None = None
    removed_handles: int = 0
    # With the agent: why it stopped (exit_reason "done",
    # "max_agent_steps", "repeated_search", "user": told to answer now, or
    # "timeout": AGENT_TIMEOUT_S), its LLM turns, calls per tool, the tokens of its
    # turns (also counted in `usage`), and its closing check of the question's
    # parts, each with the source it named or null.
    agent: dict | None = None
    model: str
    prompt_version: str
    # Wall time per step: embed, search, rerank, generate; total for the whole
    # answer.
    timings_ms: dict[str, float]
    usage: dict[str, int]
    created_at: str | None = None
    # A failed turn: the service that could not be reached, or the class of
    # the exception that ended it.
    error: str | None = None


# A follow-up sees this many earlier turns of its conversation.
FOLLOWUP_TURNS = 3


async def carried(previous: dict, kb: str, include_superseded: bool, metadata: filters.Filters,
                  limit: int) -> list[Document]:
    """The previous turn's passages for a follow-up: the cited ones first, then
    the rest in their order, up to `limit` (the answer's passages); as they are in the index
    now, so a passage deleted or withdrawn since is left out. Each keeps the
    score it had in that turn."""
    shown = [x for x in sorted(previous["sources"], key=lambda x: not x["cited"]) if not x["chunk_id"].startswith("entity:")][:limit]
    found = await search.by_ids(clients.os_client, settings().index, [x["chunk_id"] for x in shown], [kb],
                                include_superseded, filters.clauses(metadata))
    scores = {x["chunk_id"]: x["score"] for x in shown}
    return [dataclasses.replace(d, score=scores[d.id]) for d in found]


async def run(
    user: auth.User, kb: str, question: str, use_agent: bool, include_superseded: bool,
    conversation_id: str | None = None, earlier: list[dict] | None = None, emit: agent.Emit | None = None,
    metadata: filters.Filters | None = None, documents: list[str] | None = None, thinking: str | None = None,
    open_followup: bool = False, enough: asyncio.Event | None = None,
    entity_refs: list[dict] | None = None, include_entity_mentions: bool = False,
) -> AnswerResponse:
    """Retrieve and rerank (or, with the agent or in a follow-up, gather), then
    the LLM writes claims; the record is written before the answer is
    returned. `earlier` holds a conversation's previous turns' records; failed
    and stopped ones are skipped. With `emit`, progress is reported as it
    happens: each search ("search", "step"), the agent's turns ("agent") and
    check ("parts"), the
    passages the answer is written from ("sources") and each claim as
    generated ("claim"). An answer that fails is recorded with status
    "failed" before the exception propagates; one that is cancelled (stopped)
    with status "stopped" and what it had so far before the cancellation
    propagates. `documents`: the conversation's document scope (lancy.scope),
    read whole or searched alone. `thinking`: the answer's thinking level (one
    of `answer.thinking_levels`), else the deployment's. `open_followup`: an
    open follow-up (lancy.open_answer), written from the previous turn's
    sources (or the scope read in full) without a search; the caller checks
    there is a previous turn. `enough`: once set, the agent stops searching and
    the answer is written from the passages found so far."""
    earlier = [r for r in earlier or [] if r["status"] not in ("failed", "stopped")]
    t_start = time.perf_counter()
    progress = _Progress(include_superseded=include_superseded, open_followup=open_followup)
    try:
        return await _answer(user, kb, question, use_agent, include_superseded, conversation_id, earlier, emit,
                             metadata, t_start, progress, documents or [], thinking, open_followup, enough,
                             entity_refs or [], include_entity_mentions)
    except asyncio.CancelledError:
        try:
            await _record_stopped(user, kb, question, conversation_id, earlier, metadata, progress, thinking, t_start)
        except Exception:
            logger.exception("the record of a stopped answer could not be written")
        raise
    except Exception as exc:
        await _record_failure(user, kb, question, conversation_id, earlier, metadata, progress, thinking, exc, t_start)
        raise


@dataclasses.dataclass
class _Progress:
    """What an answer has so far, for the record of one that is stopped or fails."""
    documents: list[Document] = dataclasses.field(default_factory=list)
    steps: list[StepOut] = dataclasses.field(default_factory=list)
    agent_run: dict | None = None
    timings: dict[str, float] = dataclasses.field(default_factory=dict)
    claims: list[dict] = dataclasses.field(default_factory=list)  # as streamed, before the quote check
    text: str = ""  # an open follow-up's Markdown streamed so far
    reading: str | None = None  # a document scope: "full" or "passages"
    include_superseded: bool = False  # may be forced true by a document scope
    open_followup: bool = False


def _language(question: str, earlier: list[dict]) -> str:
    """The question's language as `answer.answer` decides it."""
    lang = language.detect(question)
    return earlier[-1]["language"] if earlier and not language.named(lang) else lang


async def _record_stopped(
    user: auth.User, kb: str, question: str, conversation_id: str | None,
    earlier: list[dict], metadata: filters.Filters | None, progress: _Progress, thinking: str | None, t_start: float,
) -> None:
    """The record of a stopped answer: the passages it was being written
    from, the claims (or open Markdown) complete when it stopped, the
    searches and timings so far."""
    sources = {answer.handle(i): d for i, d in enumerate(progress.documents, start=1)}
    if progress.open_followup:
        text, cited, removed = open_answer.citations(progress.text, set(sources))
        stopped = answer.Answer("stopped", [], "", sources, _language(question, earlier), form="open",
                                markdown=text.strip(), cited=cited, removed_handles=removed)
        prompt_version = open_answer.PROMPT_VERSION
    else:
        claims = [
            answer.Claim(
                text=answer.clean_text(c["text"], [x["quote"] for x in c["citations"]]),
                citations=[answer.Citation(x["source"], x["quote"], answer.quote_found(x["quote"], sources[x["source"]].content))
                           for x in c["citations"] if x["source"] in sources],
                layout=c["layout"],
            )
            for c in progress.claims
        ]
        stopped = answer.Answer("stopped", claims, "", sources, _language(question, earlier))
        prompt_version = answer.PROMPT_VERSION
    timings = dict(progress.timings) | {"total": round((time.perf_counter() - t_start) * 1000, 1)}
    answer_id = await records.write(
        user.id, kb, question, stopped,
        llm_settings.current().model, prompt_version, timings, {}, [st.model_dump() for st in progress.steps],
        progress.agent_run, conversation_id, progress.include_superseded, None, filters.dump(metadata) if metadata else None,
        reading=progress.reading, thinking=thinking,
    )
    logger.info("answer %s stopped, recorded", answer_id)


# The services an answer calls, by setting, with the name a user is shown.
_SERVICES = {
    "llm_base_url": "the language model",
    "embed_base_url": "the embedding model",
    "rerank_url": "the reranker",
    "opensearch_url": "the search index",
}


def failure(exc: Exception) -> str:
    """Why an answer failed, without the exception's message: which service
    could not be reached, and the setting with its address; otherwise the
    exception's class."""
    s = settings()
    url = None
    match exc:
        case openai.APIConnectionError() | httpx.TransportError():
            try:
                url = str(exc.request.url)
            except RuntimeError:  # an httpx error raised without its request
                pass
        case opensearchpy.ConnectionError():
            url = s.opensearch_url
    if url:
        for setting, name in _SERVICES.items():
            # The LLM's address may be the administration's (lancy.llm_settings).
            address = llm_settings.current().base_url if setting == "llm_base_url" else getattr(s, setting)
            if url.startswith(address.rstrip("/")):
                return f"{name} cannot be reached ({setting.upper()})"
    return type(exc).__name__


async def _record_failure(
    user: auth.User, kb: str, question: str, conversation_id: str | None,
    earlier: list[dict], metadata: filters.Filters | None, progress: _Progress, thinking: str | None,
    exc: Exception, t_start: float,
) -> None:
    """The record of a failed answer: question, KB, conversation, filter and
    why it failed (`failure`), no claims or sources; a reply that was not valid
    JSON, or that reached the token limit, with its prompt. A record that cannot be written is logged; the
    answer's own exception propagates either way."""
    lang = _language(question, earlier)
    llm_io = None
    if isinstance(exc, answer.InvalidReply | answer.TokenLimitReached):
        llm_io = {"agent": None, "answer": debug.messages(exc.prompt), "reply": exc.reply}
    prompt_version = open_answer.PROMPT_VERSION if progress.open_followup else answer.PROMPT_VERSION
    failed = answer.Answer("failed", [], "", {}, lang, form="open" if progress.open_followup else "claims")
    try:
        answer_id = await records.write(
            user.id, kb, question, failed, llm_settings.current().model, prompt_version,
            {"total": round((time.perf_counter() - t_start) * 1000, 1)}, {}, [], None,
            conversation_id, progress.include_superseded, llm_io, filters.dump(metadata) if metadata else None,
            failure(exc), reading=progress.reading, thinking=thinking,
        )
    except Exception:
        logger.exception("the record of a failed answer could not be written")
        return
    logger.warning("answer %s failed (%s), recorded", answer_id, failure(exc))


async def _answer(
    user: auth.User, kb: str, question: str, use_agent: bool, include_superseded: bool,
    conversation_id: str | None, earlier: list[dict], emit: agent.Emit | None,
    metadata: filters.Filters | None, t_start: float, progress: _Progress, documents: list[str],
    thinking: str | None = None, open_followup: bool = False, enough: asyncio.Event | None = None,
    entity_refs: list[dict] | None = None, include_entity_mentions: bool = False,
) -> AnswerResponse:
    report = emit or agent._no_emit
    keep_io = await asyncio.to_thread(debug.enabled)
    agent_messages: list[dict] | None = None
    s = settings()
    tuning = await asyncio.to_thread(retrieval_settings.current)
    timings: dict[str, float] = progress.timings
    conversation = None
    if earlier:
        conversation = answer.conversation_block([
            answer.Turn(r["question"], [c["text"] for c in r["claims"]] or ([r["markdown"]] if r.get("markdown") else []),
                        r["missing"])
            for r in earlier[-FOLLOWUP_TURNS:]
        ])
    # A document scope is read whole when it fits, else searched alone; the
    # documents were chosen by name, so their status does not keep them out.
    reading = None
    if documents:
        include_superseded = progress.include_superseded = True
        t0 = time.perf_counter()
        whole = await scope.chunks(clients.os_client, s.index, kb, documents)
        fits, prompt_tokens = await scope.fits(question, whole, conversation, _language(question, earlier))
        timings["read"] = round((time.perf_counter() - t0) * 1000, 1)
        reading = progress.reading = "full" if fits else "passages"
        logger.info("document scope of %d: %d chunks, %d tokens, %s", len(documents), len(whole), prompt_tokens, reading)
    # Pre-load master-data / ERP context sources when an @-entity scope is active
    # so both the agent loop (avoiding redundant searches) and the final answer
    # see the entity's identity, brief and ERP events upfront.
    entity_docs: list[Document] = []
    entity_scope: str | None = None
    if entity_refs:
        entity_docs = await asyncio.to_thread(entities.context_documents, kb, entity_refs)
        by_id = {d.id: d.meta.get("doc_title") or d.id for d in entity_docs}
        entity_scope = ", ".join(
            by_id.get(f"entity:{ref['type']}:{ref['key']}") or f"{ref['type']}:{ref['key']}"
            for ref in entity_refs
        )

    if open_followup:
        # The previous turn's passages, all it was shown, as they are in the index now; a scope read in full instead.
        previous = earlier[-1]
        t0 = time.perf_counter()
        if reading == "full":
            documents_read = whole
        else:
            documents_read = await carried(previous, kb, include_superseded, metadata or {}, len(previous["sources"]))
        timings["read"] = timings.get("read", 0) + round((time.perf_counter() - t0) * 1000, 1)
        agent_run = None
        steps = [StepOut(query="", by="documents" if reading == "full" else "conversation",
                         passages=[answer.handle(i + 1) for i in range(len(documents_read))],
                         new=len(documents_read), ms=timings["read"])]
        await report("step", steps[0].model_dump())
    elif reading == "full":
        documents_read = whole
        agent_run = None
        steps = [StepOut(query="", by="documents", passages=[answer.handle(i + 1) for i in range(len(whole))],
                         new=len(whole), ms=timings["read"])]
        await report("step", steps[0].model_dump())
    elif use_agent or conversation:
        async def search_kb(query: str, top_k: int) -> list[Document]:
            # The agent's searches are bound to the request's filter and scope.
            found, t = await retrieve(query, kb, top_k, rerank=True, include_superseded=include_superseded,
                                      metadata=metadata, documents=documents or None,
                                      entity_refs=entity_refs or None,
                                      include_entity_mentions=include_entity_mentions)
            for k, v in t.items():
                timings[k] = round(timings.get(k, 0) + v, 1)
            return found

        previous = (await carried(earlier[-1], kb, include_superseded, metadata or {}, tuning.answer_passages)
                    if earlier else None)
        gathered = await agent.gather(clients.llm, question, search_kb, conversation, previous, report,
                                      tuning.answer_passages, tuning.agent_searches, thinking, enough,
                                      seed=entity_docs or None, entity_scope=entity_scope)
        if keep_io:
            agent_messages = debug.messages(gathered.messages)
        documents_read, steps = gathered.documents, [StepOut(**vars(st)) for st in gathered.steps]
        agent_run = {"exit_reason": gathered.exit_reason, "llm_steps": gathered.llm_steps,
                     "tool_calls": gathered.tool_calls, "token_usage": gathered.token_usage, "parts": gathered.parts}
        timings["agent"] = gathered.agent_ms  # the LLM's turns, with the searches it issued
    else:
        await report("search", {"query": question, "by": "question"})
        documents_read, found_timings = await retrieve(question, kb, tuning.answer_passages, rerank=True,
                                                       include_superseded=include_superseded, metadata=metadata,
                                                       documents=documents or None,
                                                       entity_refs=entity_refs or None,
                                                       include_entity_mentions=include_entity_mentions)
        timings.update(found_timings)
        agent_run = None
        steps = [StepOut(query=question, by="question", passages=[answer.handle(i + 1) for i in
                                                                  range(len(documents_read))],
                         new=len(documents_read), ms=round(sum(found_timings.values()), 1),
                         candidates=agent.candidates(documents_read))]
        await report("step", steps[0].model_dump())
    if entity_docs:
        seen_ids = {d.id for d in documents_read}
        documents_read = list(documents_read) + [d for d in entity_docs if d.id not in seen_ids]
    progress.documents, progress.steps, progress.agent_run = documents_read, steps, agent_run
    await report("sources", {"sources": [Source(handle=answer.handle(i), **passage(d).model_dump()).model_dump()
                                         for i, d in enumerate(documents_read, start=1)]})

    async def on_claim(claim: dict) -> None:
        progress.claims.append(claim)
        await report("claim", claim | {"text": answer.clean_text(claim["text"], [x["quote"] for x in claim.get("citations", [])])})

    async def on_phase(phase: dict) -> None:
        await report("phase", phase)

    async def on_text(text: str) -> None:
        progress.text += text
        await report("text", {"text": text})

    t0 = time.perf_counter()
    # Pre-load master-data / ERP context sources when an @-entity scope is active
    # so both the agent loop (avoiding redundant searches) and the final answer
    # see the entity's identity, brief and ERP events upfront.
    entity_docs: list[Document] = []
    entity_scope: str | None = None
    if entity_refs:
        entity_docs = await asyncio.to_thread(entities.context_documents, kb, entity_refs)
        by_id = {d.id: d.meta.get("doc_title") or d.id for d in entity_docs}
        entity_scope = ", ".join(
            by_id.get(f"entity:{ref['type']}:{ref['key']}") or f"{ref['type']}:{ref['key']}"
            for ref in entity_refs
        )

    if open_followup:
        lang = _language(question, earlier)
        written = await open_answer.write(clients.llm, question, documents_read, conversation or "", lang,
                                          on_text if emit else None, on_phase if emit else None, thinking,
                                          entity_scope=entity_scope)
        result = answer.Answer(
            "partial" if written.cut_off else "answered", [],
            "The answer reached its output limit and ends there." if written.cut_off else "",
            {answer.handle(i): d for i, d in enumerate(documents_read, start=1)}, lang, usage=written.usage,
            prompt=written.prompt, reply=written.reply, phases=written.phases, form="open", markdown=written.markdown,
            cited=written.cited, removed_handles=written.removed)
        prompt_version = open_answer.PROMPT_VERSION
    else:
        result = await answer.answer(clients.llm, question, documents_read, conversation,
                                     earlier[-1]["language"] if earlier else None, on_claim if emit else None,
                                     max_tokens=s.document_answer_max_tokens if reading == "full" else None,
                                     on_phase=on_phase if emit else None, thinking=thinking,
                                     entity_scope=entity_scope)
        prompt_version = answer.PROMPT_VERSION
    timings["generate"] = round((time.perf_counter() - t0) * 1000, 1)
    # Within it, for a streamed answer: the model reading the prompt and thinking (the rest is writing).
    if result.phases:
        timings["prompt"], timings["thinking"] = result.phases["prompt"], result.phases["thinking"]
    timings["total"] = round((time.perf_counter() - t_start) * 1000, 1)
    usage = {k: v for k, v in result.usage.items() if isinstance(v, int)}
    # The answer's own output, apart from the agent's turns: its generation speed.
    usage["answer_completion_tokens"] = usage.get("completion_tokens", 0)
    if agent_run:
        for k, v in agent_run["token_usage"].items():
            usage[k] = usage.get(k, 0) + v
    llm_io = {"agent": agent_messages, "answer": debug.messages(result.prompt), "reply": result.reply} if keep_io else None
    answer_id = await records.write(
        user.id, kb, question, result, llm_settings.current().model, prompt_version, timings, usage,
        [st.model_dump() for st in steps], agent_run, conversation_id, include_superseded, llm_io,
        filters.dump(metadata) if metadata else None, reading=reading, thinking=thinking,
    )
    return AnswerResponse(
        answer_id=answer_id,
        question=question,
        status=result.status,
        language=result.language,
        claims=[
            ClaimOut(
                text=c.text,
                layout=c.layout,
                citations=[
                    CitationOut(
                        **vars(x),
                        superseded=bool(result.sources[x.source].meta.get("superseded")),
                        invalid=bool(result.sources[x.source].meta.get("invalid")),
                    )
                    for x in c.citations
                ],
            )
            for c in result.claims
        ],
        missing=result.missing,
        sources=[Source(handle=h, **passage(d).model_dump()) for h, d in result.sources.items()],
        steps=steps,
        reading=reading,
        thinking=thinking,
        include_superseded=include_superseded,
        form="open" if open_followup else "claims",
        markdown=result.markdown if open_followup else None,
        removed_handles=result.removed_handles,
        agent=agent_run,
        model=llm_settings.current().model,
        prompt_version=prompt_version,
        timings_ms=timings,
        usage=usage,
    )


def from_record(r: dict) -> AnswerResponse:
    """A stored turn, as it was answered."""
    sources = {x["handle"]: x for x in r["sources"]}
    return AnswerResponse(
        answer_id=r["id"],
        question=r["question"],
        status=r["status"],
        language=r["language"],
        claims=[
            # Cleaned again: records written before a clean-up rule existed show cleaned too.
            ClaimOut(text=answer.clean_text(c["text"], [x["quote"] for x in c["citations"]]),
                     layout=c.get("layout", "sentence"), citations=[
                CitationOut(**x, superseded=sources[x["source"]]["superseded"], invalid=sources[x["source"]]["invalid"])
                for x in c["citations"]
            ])
            for c in r["claims"]
        ],
        missing=r["missing"],
        sources=[
            Source(handle=x["handle"], id=x["chunk_id"], doc=x["doc"], attachment=x["attachment"],
                   page_start=x["page_start"], page_end=x["page_end"], headings=x.get("headings") or [],
                   score=x["score"], text=x["text"], doc_id=x["doc_id"], revision=x["revision"],
                   version=x["version"], superseded=x["superseded"], invalid=x["invalid"],
                   external_url=x.get("external_url"), also_in=x.get("also_in") or [])
            for x in r["sources"]
        ],
        steps=[StepOut(**st) for st in r["steps"] or []],
        reading=r.get("reading"),
        thinking=r.get("thinking"),
        include_superseded=bool(r.get("include_superseded")),
        form=r.get("form") or "claims",
        markdown=r.get("markdown"),
        removed_handles=r.get("removed_handles") or 0,
        agent=r["agent"],
        model=r["model"],
        prompt_version=r["prompt_version"],
        timings_ms=r["timings_ms"],
        usage=r["usage"],
        created_at=r["created_at"],
        error=r.get("error"),
    )
