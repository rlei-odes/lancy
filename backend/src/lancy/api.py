"""HTTP API.

    uvicorn lancy.api:app --reload
"""

import logging
import math
import time
from collections.abc import AsyncIterable
from contextlib import asynccontextmanager
from typing import Literal

import asyncio
import json
import secrets

from fastapi import Depends, FastAPI, Form, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent
import httpx
from haystack import Document
from ldap3.core.exceptions import LDAPException
from pydantic import BaseModel, Field

import dataclasses
from pathlib import Path
from datetime import UTC, datetime
from dataclasses import asdict

from lancy import agent, analysis, answer, auth, batch, conversations, db, debug, directory, events, intake, kbs, oidc, parsing, ranking, records, retention, search, stats, structure, tokens, usage
from lancy.config import settings
from lancy.embedding import query_embedder


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.os_client = search.client()
    app.state.embedder = query_embedder()
    app.state.ranker = ranking.ranker()
    app.state.llm = answer.generator()
    await db.init()
    await search.ensure_mapping(app.state.os_client)
    retention_loop = asyncio.create_task(retention.loop())
    batch_loop = asyncio.create_task(batch.loop(app.state.llm, app.state.os_client))
    try:
        yield
    finally:
        retention_loop.cancel()
        batch_loop.cancel()
        await app.state.os_client.close()


# FastAPI's own OpenTelemetry instrumentation off: no spans, metrics or
# exception logs collected, and no exporter configured from the environment.
app = FastAPI(title="Lancy", lifespan=lifespan, telemetry={
    "tracing": False, "metrics": False, "logs": False, "operation_spans": False, "auto_configure": False})
logger = logging.getLogger("lancy.api")


# ── Accounts and access (lancy.auth, lancy.kbs) ──────────────────────────────

SESSION_COOKIE = "lancy_session"


def _token(request: Request) -> str | None:
    """The caller's token: the session cookie, or a Bearer header."""
    header = request.headers.get("authorization", "")
    if header.startswith("Bearer "):
        return header.removeprefix("Bearer ").strip()
    return request.cookies.get(SESSION_COOKIE)


async def current_user(request: Request) -> auth.User:
    token = _token(request)
    user = None
    if token and token.startswith(auth.SESSION_PREFIX):
        user = await asyncio.to_thread(auth.session_user, token)
    if user is None:
        raise HTTPException(status_code=401, detail="not logged in, or the session has ended")
    return user


async def admin_user(user: auth.User = Depends(current_user)) -> auth.User:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="admins only")
    return user


async def _readable_kb(kb: str, user: auth.User) -> None:
    """404 for a KB the user may not read, as for one that does not exist."""
    if not await asyncio.to_thread(kbs.can_read, user, kb):
        raise HTTPException(status_code=404, detail="no such KB")


async def _api_token(request: Request, scope: str | None) -> auth.User | None:
    """The caller as an API token (lancy.tokens) holding `scope` (None: any);
    None when the request carries no API token."""
    token = _token(request)
    if not token or not token.startswith(tokens.PREFIX):
        return None
    t = await asyncio.to_thread(tokens.lookup, token)
    if t is None:
        raise HTTPException(status_code=401, detail="invalid API token")
    if scope is not None and scope not in t.scopes:
        raise HTTPException(status_code=403, detail=f"the API token lacks the scope {scope}")
    return auth.token_user(t)


def caller(scope: str | None):
    """A logged-in user, or an API token holding `scope` (None: any). A
    token reads only its KBs (lancy.kbs.readable)."""
    async def dependency(request: Request) -> auth.User:
        return await _api_token(request, scope) or await current_user(request)
    return dependency


def intake_caller(scope: str):
    """An API token holding `scope`, or an admin session: the intake routes."""
    async def dependency(request: Request) -> auth.User:
        return await _api_token(request, scope) or await admin_user(await current_user(request))
    return dependency


async def _intake_kb(user: auth.User, kb: str) -> None:
    """404 for a KB outside an API token's KBs, as for one that does not exist."""
    if user.token is not None and kb not in await asyncio.to_thread(tokens.kbs_of, user.token):
        raise HTTPException(status_code=404, detail="no such KB")


class LoginRequest(BaseModel):
    username: str
    password: str


class Me(BaseModel):
    id: str
    username: str
    display_name: str
    source: str
    is_admin: bool
    groups: list[str]
    kbs: list[dict]


async def _me(user: auth.User) -> Me:
    return Me(id=user.id, username=user.username, display_name=user.display_name, source=user.source,
              is_admin=user.is_admin, groups=sorted(user.groups), kbs=await asyncio.to_thread(kbs.readable, user))


@app.post("/api/v1/auth/login")
async def login(request: LoginRequest, http: Request, response: Response) -> dict:
    """Log in with the directory account (or a local one, in development).
    Sets the session cookie and returns the token for Bearer use. After too
    many failed logins for the user name or from the address, 429 with
    Retry-After, without asking the directory. Every attempt is logged."""
    # The client's address; behind the frontend, uvicorn takes it from
    # X-Forwarded-For when the proxy is in FORWARDED_ALLOW_IPS.
    address = http.client.host if http.client else None
    name = auth.login_name(request.username)

    def log(outcome: str, user_id: str | None = None) -> None:
        events.record("login", outcome, user_id=user_id, username=name, address=address)

    if (wait := await asyncio.to_thread(auth.login_wait, request.username, address)) is not None:
        await asyncio.to_thread(log, "blocked")
        raise HTTPException(status_code=429, detail="too many failed logins; try again later",
                            headers={"Retry-After": str(math.ceil(wait))})
    try:
        token = await asyncio.to_thread(auth.login, request.username, request.password)
    except LDAPException as exc:
        await asyncio.to_thread(log, "error")
        raise HTTPException(status_code=503, detail="directory not reachable") from exc
    if token is None:
        await asyncio.to_thread(log, "failed")
        raise HTTPException(status_code=401, detail="wrong user name or password")
    s = settings()
    response.set_cookie(SESSION_COOKIE, token, max_age=int(s.session_hours * 3600), httponly=True,
                        secure=s.cookie_secure, samesite="lax")
    user = await asyncio.to_thread(auth.session_user, token)
    await asyncio.to_thread(log, "success", user.id)
    return {"token": token, "user": await _me(user)}


@app.post("/api/v1/auth/logout", status_code=204)
async def logout(request: Request, response: Response) -> None:
    if token := _token(request):
        await asyncio.to_thread(auth.logout, token)
    response.delete_cookie(SESSION_COOKIE)


@app.get("/api/v1/auth/me")
async def me(user: auth.User = Depends(current_user)) -> Me:
    """The logged-in user, their groups and the KBs they may read."""
    return await _me(user)


@app.get("/api/v1/kbs")
async def readable_kbs(user: auth.User = Depends(caller(None))) -> list[dict]:
    """The KBs the user, or the API token, may read."""
    return await asyncio.to_thread(kbs.readable, user)


class RetrieveRequest(BaseModel):
    query: str = Field(min_length=1)
    kb: str
    top_k: int = Field(default=20, ge=1, le=200)
    # Defaults to the configured pipeline; the alternative exists for the eval.
    search_pipeline: Literal["lancy-rrf", "lancy-minmax"] | None = None
    # Defaults to the configured boost; the alternative exists for the eval.
    title_boost: float | None = Field(default=None, ge=0)
    # Cross-encoder over the hybrid candidates.
    rerank: bool = False
    # Defaults to the configured number; the alternative exists for the eval.
    rerank_candidates: int | None = Field(default=None, ge=1, le=500)
    # Also search superseded and invalid versions of pushed documents.
    include_superseded: bool = False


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


class RetrieveResponse(BaseModel):
    passages: list[Passage]
    # Wall time per step: embed, search, rerank (0 without reranking).
    timings_ms: dict[str, float]


async def _retrieve(
    query: str,
    kb: str,
    top_k: int,
    rerank: bool,
    search_pipeline: str | None = None,
    title_boost: float | None = None,
    rerank_candidates: int | None = None,
    include_superseded: bool = False,
) -> tuple[list[Document], dict[str, float]]:
    """Hybrid search, then the cross-encoder if `rerank`; returns the passages
    and the wall time per step (embed, search, rerank) in ms."""
    s = settings()
    t0 = time.perf_counter()
    embedding = (await app.state.embedder.run_async(text=query))["embedding"]
    t1 = time.perf_counter()
    retriever = search.HybridRetriever(app.state.os_client, s.index, search_pipeline or s.search_pipeline)
    pool = rerank_candidates or s.rerank_candidates
    documents = (
        await retriever.run_async(
            query=query,
            query_embedding=embedding,
            kbs=[kb],
            top_k=max(top_k, pool) if rerank else top_k,
            title_boost=s.title_boost if title_boost is None else title_boost,
            include_superseded=include_superseded,
        )
    )["documents"]
    t2 = time.perf_counter()
    if rerank and documents:
        instruction = await asyncio.to_thread(kbs.rerank_instruction, kb)
        documents = await app.state.ranker.rerank(query, documents, top_k, instruction)
    t3 = time.perf_counter()
    timings = {"embed": t1 - t0, "search": t2 - t1, "rerank": t3 - t2}
    return documents, {k: round(v * 1000, 1) for k, v in timings.items()}


def _passage(d: Document) -> Passage:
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
    )


@app.post("/api/v1/retrieve")
async def retrieve(request: RetrieveRequest, user: auth.User = Depends(caller("search"))) -> RetrieveResponse:
    """Retrieval Probe: ranked passages for a query. Also feeds the eval harness."""
    await _readable_kb(request.kb, user)
    documents, timings = await _retrieve(
        request.query,
        request.kb,
        request.top_k,
        request.rerank,
        request.search_pipeline,
        request.title_boost,
        request.rerank_candidates,
        request.include_superseded,
    )
    return RetrieveResponse(timings_ms=timings, passages=[_passage(d) for d in documents])


class AnswerRequest(BaseModel):
    question: str = Field(min_length=1)
    kb: str
    # Also answer from superseded and invalid versions of pushed documents;
    # their citations are marked.
    include_superseded: bool = False
    # The LLM may search again for what the first passages lack (lancy.agent);
    # being measured before it becomes the default.
    agent: bool = False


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
    no query)."""
    query: str
    by: Literal["question", "agent", "conversation"]
    passages: list[str]  # handles in `sources`, best first
    new: int  # passages not found by an earlier step
    ms: float


class AnswerResponse(BaseModel):
    # ID of the answer record (`GET /api/v1/answers/{id}`).
    answer_id: str
    question: str
    status: Literal["answered", "partial", "insufficient_evidence"]
    # ISO 639-1 code of the question; the claims are written in it.
    language: str
    claims: list[ClaimOut]
    missing: str
    # Every passage the model was shown, by handle, in rank order (with the
    # agent: in the order found).
    sources: list[Source]
    # The searches behind the sources; one without the agent.
    steps: list[StepOut]
    # With the agent: why it stopped (exit_reason "done" or
    # "max_agent_steps"), its LLM turns, calls per tool, the tokens of its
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


# A follow-up sees this many earlier turns of its conversation.
FOLLOWUP_TURNS = 3


async def _carried(previous: dict, kb: str, include_superseded: bool) -> list[Document]:
    """The previous turn's passages for a follow-up: the cited ones first, then
    the rest in their order, up to ANSWER_PASSAGES; as they are in the index
    now, so a passage deleted or withdrawn since is left out. Each keeps the
    score it had in that turn."""
    shown = sorted(previous["sources"], key=lambda x: not x["cited"])[: settings().answer_passages]
    found = await search.by_ids(app.state.os_client, settings().index, [x["chunk_id"] for x in shown], [kb],
                                include_superseded)
    scores = {x["chunk_id"]: x["score"] for x in shown}
    return [dataclasses.replace(d, score=scores[d.id]) for d in found]


async def _answer(
    user: auth.User, kb: str, question: str, use_agent: bool, include_superseded: bool,
    conversation_id: str | None = None, earlier: list[dict] | None = None, emit: agent.Emit | None = None,
) -> AnswerResponse:
    """Retrieve and rerank (or, with the agent or in a follow-up, gather), then
    the LLM writes claims; the record is written before the answer is
    returned. `earlier` holds a conversation's previous turns' records. With
    `emit`, progress is reported as it happens: each search ("search",
    "step"), the agent's check ("parts"), the passages the answer is written
    from ("sources") and each claim as generated ("claim")."""
    report = emit or agent._no_emit
    keep_io = await asyncio.to_thread(debug.enabled)
    agent_messages: list[dict] | None = None
    s = settings()
    t_start = time.perf_counter()
    timings: dict[str, float] = {}
    conversation = None
    if earlier:
        conversation = answer.conversation_block([
            answer.Turn(r["question"], [c["text"] for c in r["claims"]], r["missing"])
            for r in earlier[-FOLLOWUP_TURNS:]
        ])
    if use_agent or conversation:
        async def retrieve(query: str, top_k: int) -> list[Document]:
            found, t = await _retrieve(query, kb, top_k, rerank=True, include_superseded=include_superseded)
            for k, v in t.items():
                timings[k] = round(timings.get(k, 0) + v, 1)
            return found

        carried = await _carried(earlier[-1], kb, include_superseded) if earlier else None
        gathered = await agent.gather(app.state.llm, question, retrieve, conversation, carried, report)
        if keep_io:
            agent_messages = debug.messages(gathered.messages)
        documents, steps = gathered.documents, [StepOut(**vars(st)) for st in gathered.steps]
        agent_run = {"exit_reason": gathered.exit_reason, "llm_steps": gathered.llm_steps,
                     "tool_calls": gathered.tool_calls, "token_usage": gathered.token_usage, "parts": gathered.parts}
        timings["agent"] = gathered.agent_ms  # the LLM's turns, with the searches it issued
    else:
        await report("search", {"query": question, "by": "question"})
        documents, timings = await _retrieve(question, kb, s.answer_passages, rerank=True,
                                             include_superseded=include_superseded)
        agent_run = None
        steps = [StepOut(query=question, by="question", passages=[answer.handle(i + 1) for i in
                                                                  range(len(documents))],
                         new=len(documents), ms=sum(timings.values()))]
        await report("step", steps[0].model_dump())
    await report("sources", {"sources": [Source(handle=answer.handle(i), **_passage(d).model_dump()).model_dump()
                                         for i, d in enumerate(documents, start=1)]})

    async def on_claim(claim: dict) -> None:
        await report("claim", claim | {"text": answer.clean_text(claim["text"])})

    t0 = time.perf_counter()
    result = await answer.answer(app.state.llm, question, documents, conversation,
                                 earlier[-1]["language"] if earlier else None, on_claim if emit else None)
    timings["generate"] = round((time.perf_counter() - t0) * 1000, 1)
    timings["total"] = round((time.perf_counter() - t_start) * 1000, 1)
    usage = {k: v for k, v in result.usage.items() if isinstance(v, int)}
    # The answer's own output, apart from the agent's turns: its generation speed.
    usage["answer_completion_tokens"] = usage.get("completion_tokens", 0)
    if agent_run:
        for k, v in agent_run["token_usage"].items():
            usage[k] = usage.get(k, 0) + v
    llm_io = {"agent": agent_messages, "answer": debug.messages(result.prompt), "reply": result.reply} if keep_io else None
    answer_id = await records.write(
        user.id, kb, question, result, s.llm_model, answer.PROMPT_VERSION, timings, usage,
        [st.model_dump() for st in steps], agent_run, conversation_id, include_superseded, llm_io,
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
        sources=[Source(handle=h, **_passage(d).model_dump()) for h, d in result.sources.items()],
        steps=steps,
        agent=agent_run,
        model=s.llm_model,
        prompt_version=answer.PROMPT_VERSION,
        timings_ms=timings,
        usage=usage,
    )


def _from_record(r: dict) -> AnswerResponse:
    """A stored turn, as it was answered."""
    sources = {x["handle"]: x for x in r["sources"]}
    return AnswerResponse(
        answer_id=r["id"],
        question=r["question"],
        status=r["status"],
        language=r["language"],
        claims=[
            # Cleaned again: records written before a clean-up rule existed show cleaned too.
            ClaimOut(text=answer.clean_text(c["text"]), layout=c.get("layout", "sentence"), citations=[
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
                   version=x["version"], superseded=x["superseded"], invalid=x["invalid"])
            for x in r["sources"]
        ],
        steps=[StepOut(**st) for st in r["steps"] or []],
        agent=r["agent"],
        model=r["model"],
        prompt_version=r["prompt_version"],
        timings_ms=r["timings_ms"],
        usage=r["usage"],
        created_at=r["created_at"],
    )


class ChunkOut(Passage):
    chunk_index: int | None = None
    tokens: int | None = None


class ChunkPage(BaseModel):
    total: int
    chunks: list[ChunkOut]
    # The documents among the matching chunks (all of the KB's without a
    # filter), each with its chunk count: the browser's document selection.
    documents: list[dict]


@app.get("/api/v1/kbs/{kb}/chunk-documents")
async def kb_chunk_documents(kb: str, name: str = "", limit: int = Query(search.FIND_DOCUMENTS, ge=1, le=batch.MAX_DOCUMENTS),
                             user: auth.User = Depends(caller("chunks:read"))) -> dict:
    """Chunk browser and batch analysis: the KB's documents whose path
    contains `name`, with chunk counts and token sizes; the first `limit` by
    path, and how many match."""
    await _readable_kb(kb, user)
    return await search.find_documents(app.state.os_client, settings().index, kb, name, limit)


@app.get("/api/v1/kbs/{kb}/chunks")
async def kb_chunks(
    kb: str, doc: str | None = None, text: str | None = None, offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100), user: auth.User = Depends(caller("chunks:read")),
) -> ChunkPage:
    """Chunk browser: a KB's chunks in document order, or those containing
    every word of `text` by relevance; optionally of one document."""
    await _readable_kb(kb, user)
    page = await search.browse(app.state.os_client, settings().index, kb, doc, text, offset, limit)
    return ChunkPage(
        total=page["total"],
        documents=page["documents"],
        # In document order the hits have no score.
        chunks=[ChunkOut(**_passage(dataclasses.replace(d, score=d.score or 0.0)).model_dump(),
                         chunk_index=d.meta.get("chunk_index"), tokens=d.meta.get("tokens")) for d in page["chunks"]],
    )


# ── Citation viewer: a document's original and where its chunks sit ─────────


class DocumentPositions(BaseModel):
    doc: str
    filename: str
    original: bool        # the original file can be fetched (`/file`)
    chunks: list[dict]    # {id, part, chunk_index, page_start, page_end, boxes: [{page, box: [l, t, r, b]}]}


@app.get("/api/v1/kbs/{kb}/positions")
async def kb_positions(kb: str, doc: str, user: auth.User = Depends(caller("chunks:read"))) -> DocumentPositions:
    """For the citation viewer: where each chunk of a document sits on its
    pages (boxes as fractions of the page, origin top left), and whether the
    original can be fetched."""
    await _readable_kb(kb, user)
    chunks = await search.positions(app.state.os_client, settings().index, kb, doc)
    if not chunks:
        raise HTTPException(status_code=404, detail="no such document in this KB")
    return DocumentPositions(doc=doc, filename=Path(doc).name, chunks=chunks,
                             original=await asyncio.to_thread(intake.original, kb, doc) is not None)


class ParsedPart(BaseModel):
    attachment: str | None     # None: the file itself; else an email attachment's name
    blocks: list[dict]         # lancy.structure.blocks


def _parsed(path: Path) -> list[ParsedPart] | None:
    result = parsing.cached(path)
    if result is None:
        return None
    parsing.clean(result)  # as the chunks were cleaned
    return [ParsedPart(attachment=p.attachment, blocks=structure.blocks(p.doc)) for p in result.parts]


@app.get("/api/v1/kbs/{kb}/parsed")
async def kb_parsed(kb: str, doc: str, user: auth.User = Depends(caller("chunks:read"))) -> list[ParsedPart]:
    """A document as Docling parsed it, in reading order, per part (the file,
    then an email's attachments): what the citation viewer shows for formats
    without pages. From the parse cache only; never parses."""
    await _readable_kb(kb, user)
    if not await search.has_document(app.state.os_client, settings().index, kb, doc):
        raise HTTPException(status_code=404, detail="no such document in this KB")
    path = await asyncio.to_thread(intake.original, kb, doc)
    parts = await asyncio.to_thread(_parsed, path) if path else None
    if parts is None:
        raise HTTPException(status_code=404, detail="the parsed document is not available")
    return parts


@app.get("/api/v1/kbs/{kb}/file")
async def kb_file(kb: str, doc: str, download: bool = False,
                  user: auth.User = Depends(caller("documents:read"))) -> FileResponse:
    """The original file of a document in the index (also a superseded or
    invalid version), shown in the browser or, with `download`, saved."""
    await _readable_kb(kb, user)
    if not await search.has_document(app.state.os_client, settings().index, kb, doc):
        raise HTTPException(status_code=404, detail="no such document in this KB")
    path = await asyncio.to_thread(intake.original, kb, doc)
    if path is None:
        raise HTTPException(status_code=404, detail="the original of this document is not available")
    return FileResponse(path, filename=Path(doc).name, content_disposition_type="attachment" if download else "inline")


@app.post("/api/v1/answer")
async def answer_question(request: AnswerRequest, user: auth.User = Depends(caller("answer"))) -> AnswerResponse:
    """Answer a question from the KB: retrieve and rerank, then the LLM writes
    claims, each cited by source handle and verbatim quote. Stateless: the
    answer is not part of a conversation."""
    await _readable_kb(request.kb, user)
    return await _answer(user, request.kb, request.question, request.agent, request.include_superseded)


# ── Conversations (lancy.conversations) ──────────────────────────────────────


class ConversationRequest(BaseModel):
    kb: str


class ConversationOut(BaseModel):
    id: str
    kb: str
    title: str  # the first question until renamed; empty before it
    created_at: str
    updated_at: str  # the last turn
    turns: int


class ConversationTurns(ConversationOut):
    answers: list[AnswerResponse]  # oldest first


class RenameRequest(BaseModel):
    title: str = Field(min_length=1, max_length=conversations.TITLE_CHARS)


class TurnRequest(BaseModel):
    question: str = Field(min_length=1)
    include_superseded: bool = False
    # On the first turn: the LLM may search again for what the first passages
    # lack. A follow-up always goes through the agent loop, which decides
    # whether the previous turn's passages suffice.
    agent: bool = False


async def _conversation(conversation_id: str, user: auth.User) -> dict:
    """The user's own conversation on a KB they may read; 404 for any other."""
    readable = {kb["name"] for kb in await asyncio.to_thread(kbs.readable, user)}
    found = await asyncio.to_thread(conversations.get, user.id, conversation_id, readable)
    if found is None:
        raise HTTPException(status_code=404, detail="no such conversation")
    return found


async def _owned_conversation(conversation_id: str, user: auth.User = Depends(current_user)) -> dict:
    return await _conversation(conversation_id, user)


@app.get("/api/v1/conversations")
async def list_conversations(user: auth.User = Depends(current_user)) -> list[ConversationOut]:
    """The user's conversations with at least one answer, the most recent first."""
    readable = {kb["name"] for kb in await asyncio.to_thread(kbs.readable, user)}
    return [ConversationOut(**c) for c in await asyncio.to_thread(conversations.list_for, user.id, readable)]


@app.post("/api/v1/conversations", status_code=201)
async def create_conversation(request: ConversationRequest, user: auth.User = Depends(current_user)) -> ConversationOut:
    """A new conversation on one KB, fixed for all its turns."""
    await _readable_kb(request.kb, user)
    return ConversationOut(**await asyncio.to_thread(conversations.create, user.id, request.kb))


@app.get("/api/v1/conversations/{conversation_id}")
async def get_conversation(conversation_id: str, user: auth.User = Depends(current_user)) -> ConversationTurns:
    """A conversation with every answer in it."""
    c = await _conversation(conversation_id, user)
    answers = [_from_record(r) for r in await records.for_conversation(conversation_id)]
    return ConversationTurns(**c, turns=len(answers), answers=answers)


@app.patch("/api/v1/conversations/{conversation_id}")
async def rename_conversation(
    conversation_id: str, request: RenameRequest, user: auth.User = Depends(current_user)
) -> dict:
    await _conversation(conversation_id, user)
    await asyncio.to_thread(conversations.rename, conversation_id, " ".join(request.title.split()))
    return {"renamed": conversation_id}


@app.delete("/api/v1/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: str, user: auth.User = Depends(current_user)) -> None:
    """Hide the conversation; its answer records stay."""
    await _conversation(conversation_id, user)
    await asyncio.to_thread(conversations.delete, conversation_id)


@app.post("/api/v1/conversations/{conversation_id}/answer")
async def answer_in_conversation(
    conversation_id: str, request: TurnRequest, user: auth.User = Depends(current_user)
) -> AnswerResponse:
    """The next turn: answered from the conversation's KB; a follow-up sees the
    earlier turns and starts from the previous turn's passages."""
    c = await _conversation(conversation_id, user)
    earlier = await records.for_conversation(conversation_id)
    result = await _answer(user, c["kb"], request.question, request.agent, request.include_superseded,
                           conversation_id, earlier)
    await asyncio.to_thread(conversations.turn_added, conversation_id, request.question)
    return result


# Answers still running after their client left; kept so they finish and are
# recorded.
_running: set[asyncio.Task] = set()


def _no_transform(response: Response) -> None:
    """Proxies must pass the events on as they come: compressing middleware
    (Next.js's among them) holds a gzipped stream back until it ends. Set in a
    dependency, since a streaming route's own body runs after the headers."""
    response.headers["Cache-Control"] = "no-transform"


@app.post("/api/v1/conversations/{conversation_id}/answer/stream", response_class=EventSourceResponse,
          dependencies=[Depends(_no_transform)])
async def stream_in_conversation(
    conversation_id: str, request: TurnRequest, user: auth.User = Depends(current_user),
    c: dict = Depends(_owned_conversation),
) -> AsyncIterable[ServerSentEvent]:
    """The next turn, as server-sent events while it is answered: "search"
    (a search starts: query, by), "step" (it returned: as in `steps`),
    "parts" (the agent's check), "sources" (the passages the answer is
    written from, by handle), "claim" (each claim as generated: layout, text,
    citations without the quote check), then "answer" (the whole response,
    as the JSON route returns it) or "error" (detail). The answer runs to the
    end and is recorded even if the client leaves. The conversation is
    checked by a dependency, so a refusal comes before the stream starts."""
    earlier = await records.for_conversation(conversation_id)
    queue: asyncio.Queue[ServerSentEvent | None] = asyncio.Queue()

    async def emit(event: str, data: dict) -> None:
        await queue.put(ServerSentEvent(event=event, data=data))

    async def run() -> None:
        try:
            result = await _answer(user, c["kb"], request.question, request.agent, request.include_superseded,
                                   conversation_id, earlier, emit)
            await asyncio.to_thread(conversations.turn_added, conversation_id, request.question)
            await emit("answer", result.model_dump())
        except Exception as exc:
            logger.exception("answer in a conversation failed")
            await emit("error", {"detail": f"the answer failed ({type(exc).__name__})"})
        finally:
            await queue.put(None)

    task = asyncio.create_task(run())
    _running.add(task)
    task.add_done_callback(_running.discard)
    while (event := await queue.get()) is not None:
        yield event


@app.get("/api/v1/answers/{answer_id}")
async def answer_record(answer_id: str, user: auth.User = Depends(current_user)) -> dict:
    """The stored record of an answer: question, claims, every passage shown,
    model, prompt version, timings. The asking user's own, or any for an admin."""
    record = await records.get(answer_id)
    if record is None or (record["user_id"] != user.id and not user.is_admin):
        raise HTTPException(status_code=404, detail="no answer record with this ID")
    return record


class AnswerView(BaseModel):
    kb: str
    conversation_id: str | None
    answer: AnswerResponse


@app.get("/api/v1/answers/{answer_id}/view")
async def answer_view(answer_id: str, user: auth.User = Depends(current_user)) -> AnswerView:
    """An answer as the chat shows it, with its KB and conversation: what the
    citation viewer opens. The asking user's own, or any for an admin."""
    record = await records.get(answer_id)
    if record is None or (record["user_id"] != user.id and not user.is_admin):
        raise HTTPException(status_code=404, detail="no answer record with this ID")
    return AnswerView(kb=record["kb"], conversation_id=record["conversation_id"], answer=_from_record(record))


# ── Batch analysis (lancy.analysis, lancy.batch) ─────────────────────────────


class AnalyzeRequest(BaseModel):
    doc: str = Field(min_length=1)
    questions: list[analysis.Question] = Field(min_length=1, max_length=analysis.MAX_QUESTIONS)


class AnalyzeResponse(BaseModel):
    doc: str
    status: Literal["ok", "too_long", "not_found"]
    answers: list[dict]   # per question: {answer, quote, quote_found}
    tokens: int           # the document's prompt in the model's tokens
    parts: int            # read in this many parts
    ms: int


@app.post("/api/v1/kbs/{kb}/analyze")
async def analyze_document(kb: str, request: AnalyzeRequest, user: auth.User = Depends(caller("batch"))) -> AnalyzeResponse:
    """Process a full document: each question answered from the document's
    whole text (in parts when it is longer than the model's context), with
    the quote that supports it; null where the document does not say."""
    await _readable_kb(kb, user)
    a = await analysis.analyze(app.state.llm, app.state.os_client, kb, request.doc, request.questions)
    return AnalyzeResponse(doc=request.doc, status=a.status, answers=a.answers, tokens=a.tokens, parts=a.parts, ms=a.ms)


class BatchJobRequest(BaseModel):
    kb: str
    title: str = Field(default="", max_length=200)
    questions: list[analysis.Question] = Field(min_length=1, max_length=analysis.MAX_QUESTIONS)
    docs: list[str] = Field(min_length=1, max_length=batch.MAX_DOCUMENTS)


@app.get("/api/v1/batch/jobs")
async def batch_jobs(user: auth.User = Depends(caller("batch"))) -> list[dict]:
    """The caller's batch jobs, newest first, with counts by document status."""
    return await asyncio.to_thread(batch.list_for, user.id)


@app.post("/api/v1/batch/jobs", status_code=201)
async def batch_create(request: BatchJobRequest, user: auth.User = Depends(caller("batch"))) -> dict:
    """Start a job: the questions put to each document, one after another, on the server."""
    await _readable_kb(request.kb, user)
    job = await asyncio.to_thread(batch.create, user.id, request.kb, request.title.strip(), request.questions, request.docs)
    batch.wake()
    return job


async def _batch_job(job_id: str, user: auth.User) -> dict:
    job = await asyncio.to_thread(batch.get, user.id, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no such batch job")
    return job


@app.get("/api/v1/batch/jobs/{job_id}")
async def batch_job(job_id: str, user: auth.User = Depends(caller("batch"))) -> dict:
    """A job with each document's status and answers."""
    return await _batch_job(job_id, user)


@app.post("/api/v1/batch/jobs/{job_id}/stop")
async def batch_stop(job_id: str, user: auth.User = Depends(caller("batch"))) -> dict:
    """Stop after the document under way."""
    await _batch_job(job_id, user)
    await asyncio.to_thread(batch.stop, user.id, job_id)
    return await _batch_job(job_id, user)


@app.post("/api/v1/batch/jobs/{job_id}/resume")
async def batch_resume(job_id: str, user: auth.User = Depends(caller("batch"))) -> dict:
    """Continue: the documents still missing and those that failed."""
    job = await _batch_job(job_id, user)
    await _readable_kb(job["kb"], user)
    await asyncio.to_thread(batch.resume, user.id, job_id)
    batch.wake()
    return await _batch_job(job_id, user)


@app.delete("/api/v1/batch/jobs/{job_id}", status_code=204)
async def batch_delete(job_id: str, user: auth.User = Depends(caller("batch"))) -> None:
    if not await asyncio.to_thread(batch.delete, user.id, job_id):
        raise HTTPException(status_code=404, detail="no such batch job")


@app.get("/api/v1/batch/jobs/{job_id}/export")
async def batch_export(job_id: str, format: Literal["csv", "json"] = "csv",
                       user: auth.User = Depends(caller("batch"))) -> Response:
    """The results as CSV (a row per document, answer and quote per question) or JSON."""
    job = await _batch_job(job_id, user)
    name = f"batch-{job_id[:8]}.{format}"
    headers = {"Content-Disposition": f'attachment; filename="{name}"'}
    if format == "json":
        body = json.dumps({k: job[k] for k in ("kb", "title", "questions", "status", "created_at", "items")}, ensure_ascii=False, indent=1)
        return Response(body, media_type="application/json", headers=headers)
    return PlainTextResponse(batch.export_csv(job), media_type="text/csv; charset=utf-8", headers=headers)


class QuestionSetRequest(BaseModel):
    questions: list[analysis.Question] = Field(min_length=1, max_length=analysis.MAX_QUESTIONS)


@app.get("/api/v1/batch/question-sets")
async def batch_question_sets(user: auth.User = Depends(caller("batch"))) -> list[dict]:
    """The caller's saved question sets."""
    return await asyncio.to_thread(batch.question_sets, user.id)


@app.put("/api/v1/batch/question-sets/{name}")
async def batch_save_question_set(name: str, request: QuestionSetRequest, user: auth.User = Depends(caller("batch"))) -> dict:
    name = name.strip()
    if not name or len(name) > 100:
        raise HTTPException(status_code=422, detail="a question set needs a name of at most 100 characters")
    await asyncio.to_thread(batch.save_question_set, user.id, name, request.questions)
    return {"name": name}


@app.delete("/api/v1/batch/question-sets/{name}", status_code=204)
async def batch_delete_question_set(name: str, user: auth.User = Depends(caller("batch"))) -> None:
    if not await asyncio.to_thread(batch.delete_question_set, user.id, name):
        raise HTTPException(status_code=404, detail="no such question set")


# ── DMS intake (lancy.intake) ────────────────────────────────────────────────

_VERSION_PATH = "/api/v1/kbs/{kb}/documents/{doc_id}/revisions/{revision}/versions/{version}"


class PushResponse(BaseModel):
    # None when this version is indexed already with the same file content.
    job_id: str | None
    unchanged: bool


@app.put(_VERSION_PATH, status_code=202)
async def push_document(
    kb: str,
    doc_id: str,
    revision: str,
    version: str,
    response: Response,
    file: UploadFile,
    metadata: str = Form("{}", description="JSON: the fixed fields (lancy.intake.FIXED_FIELDS), `related`, anything else"),
    delete_previous: bool = Form(False, description="delete the document's other versions once this one is indexed"),
    user: auth.User = Depends(intake_caller("documents:write")),
) -> PushResponse:
    """Push one document version (the PDF, or an email with its attachments).
    Queues a job for the ingest worker; GET /api/v1/jobs/{job_id} follows it.
    The KB's service token, or an admin session."""
    await _intake_kb(user, kb)
    if not await asyncio.to_thread(kbs.exists, kb):
        raise HTTPException(status_code=404, detail="no such KB")
    try:
        meta = json.loads(metadata)
        if not isinstance(meta, dict):
            raise ValueError("metadata must be a JSON object")
        intake.split_metadata(meta)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    data = await file.read()
    job_id = await asyncio.to_thread(
        intake.push, kb, doc_id, revision, version, file.filename or "document", data, meta, delete_previous
    )
    if job_id is None:
        response.status_code = 200
    return PushResponse(job_id=job_id, unchanged=job_id is None)


@app.get("/api/v1/jobs/{job_id}")
async def intake_job(job_id: str, user: auth.User = Depends(intake_caller("documents:read"))) -> dict:
    """State of an intake job: queued, running (with its step), done, failed, cancelled."""
    job = await asyncio.to_thread(intake.get_job, job_id)
    if job is None or (user.token is not None and job["kb"] not in await asyncio.to_thread(tokens.kbs_of, user.token)):
        raise HTTPException(status_code=404, detail="no intake job with this ID")
    return job


@app.post("/api/v1/jobs/{job_id}/cancel")
async def cancel_intake_job(job_id: str, user: auth.User = Depends(intake_caller("documents:write"))) -> dict:
    """Cancel a queued job at once, a running one at its next step."""
    await intake_job(job_id, user)
    job = await asyncio.to_thread(intake.cancel_job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no intake job with this ID")
    if job["state"] == "cancelled":  # a running job is logged when the worker stops it
        await asyncio.to_thread(lambda: _log_ingest(job, "cancelled", **_job_detail(job)))
    return job


@app.get("/api/v1/kbs/{kb}/documents")
async def kb_documents(kb: str, doc_id: str | None = None, user: auth.User = Depends(intake_caller("documents:read"))) -> list[dict]:
    """Every pushed version of the KB's documents, tombstones included, with
    status, current flag, content hash, dates, metadata as pushed and links:
    what the pushing side reconciles against."""
    await _intake_kb(user, kb)
    return await asyncio.to_thread(intake.list_versions, kb, doc_id)


@app.get("/api/v1/kbs/{kb}/indexed")
async def kb_indexed_documents(kb: str, user: auth.User = Depends(intake_caller("documents:read"))) -> list[dict]:
    """The KB's documents as the search index holds them, each with its chunk
    count: also those loaded by the corpus ingest, which have no intake record."""
    await _intake_kb(user, kb)
    if not await asyncio.to_thread(kbs.exists, kb):
        raise HTTPException(status_code=404, detail="no such KB")
    return await stats.indexed_documents(app.state.os_client, settings().index, kb)


@app.get("/api/v1/kbs/{kb}/documents/{doc_id}/related")
async def related_documents(kb: str, doc_id: str, user: auth.User = Depends(intake_caller("documents:read"))) -> list[str]:
    """Documents linked to this one, in either direction."""
    await _intake_kb(user, kb)
    return await asyncio.to_thread(intake.related_to, kb, doc_id)


class StatusRequest(BaseModel):
    invalid: bool


@app.patch(_VERSION_PATH)
async def set_version_status(
    kb: str, doc_id: str, revision: str, version: str, request: StatusRequest,
    user: auth.User = Depends(intake_caller("documents:write")),
) -> dict:
    """Set a version invalid (kept, never searched by default) or valid again."""
    await _intake_kb(user, kb)
    v = await asyncio.to_thread(intake.get_version, kb, doc_id, revision, version)
    if v is None or v["status"] not in ("indexed", "invalid"):
        raise HTTPException(status_code=409, detail="only an indexed version can be set invalid or valid")
    await asyncio.to_thread(intake.set_invalid, kb, doc_id, revision, version, request.invalid)
    await intake.refresh(app.state.os_client, kb, doc_id)
    await asyncio.to_thread(_log_ingest, v, "invalid" if request.invalid else "valid")
    return await asyncio.to_thread(intake.get_version, kb, doc_id, revision, version)


@app.delete(_VERSION_PATH)
async def delete_version(
    kb: str, doc_id: str, revision: str, version: str, user: auth.User = Depends(intake_caller("documents:write"))
) -> dict:
    """Delete one version: chunks out of search, the record kept as a tombstone."""
    await _intake_kb(user, kb)
    n = await intake.delete(app.state.os_client, kb, doc_id, revision, version)
    if n == 0:
        raise HTTPException(status_code=404, detail="no such version, or deleted already")
    await asyncio.to_thread(_log_ingest, {"kb": kb, "doc_id": doc_id, "revision": revision, "version": version},
                            "deleted")
    return {"deleted_versions": n}


@app.delete("/api/v1/kbs/{kb}/documents/{doc_id}")
async def delete_document(kb: str, doc_id: str, user: auth.User = Depends(intake_caller("documents:write"))) -> dict:
    """Delete every version of a document; the records stay as tombstones."""
    await _intake_kb(user, kb)
    n = await intake.delete(app.state.os_client, kb, doc_id)
    if n == 0:
        raise HTTPException(status_code=404, detail="no such document, or deleted already")
    await asyncio.to_thread(lambda: events.record("ingest", "deleted", kb=kb, subject=doc_id,
                                                  detail={"versions": n}))
    return {"deleted_versions": n}


def _log_ingest(job_or_version: dict, outcome: str, **detail) -> None:
    """One ingest event for a document version (a job or a version record). Blocking."""
    j = job_or_version
    events.record("ingest", outcome, kb=j["kb"], subject=f"{j['doc_id']}/{j['revision']}/{j['version']}",
                  detail={k: v for k, v in detail.items() if v is not None})


def _job_detail(job: dict) -> dict:
    """File name and size of the job's version, and how long the job ran."""
    v = intake.get_version(job["kb"], job["doc_id"], job["revision"], job["version"])
    path = intake.file_path(job["kb"], job["doc_id"], job["revision"], job["version"], v["filename"]) if v else None
    ms = None
    if job.get("started_at"):
        ms = round((datetime.now(UTC) - datetime.fromisoformat(job["started_at"])).total_seconds() * 1000)
    return {"filename": v["filename"] if v else None, "bytes": path.stat().st_size if path and path.exists() else None,
            "duration_ms": ms}


# ── Internal: the ingest worker (lancy.worker) ───────────────────────────────
# The API is the only process on the app database (Turso locks the file per
# process); the worker claims jobs and reports their end here.


def _worker_token(authorization: str = Header("")) -> None:
    token = settings().worker_token
    if token is None:
        raise HTTPException(status_code=503, detail="internal endpoints disabled: WORKER_TOKEN is not set")
    if not secrets.compare_digest(authorization, f"Bearer {token.get_secret_value()}"):
        raise HTTPException(status_code=401, detail="invalid worker token")


_internal = [Depends(_worker_token)]


@app.post("/api/v1/internal/jobs/claim", dependencies=_internal)
async def claim_job(response: Response) -> dict | None:
    """The oldest queued job, now running, with its version (file name and
    metadata as pushed); 204 when the queue is empty."""
    job = await asyncio.to_thread(intake.claim_job)
    if job is None:
        response.status_code = 204
        return None
    v = await asyncio.to_thread(intake.get_version, job["kb"], job["doc_id"], job["revision"], job["version"])
    return {"job": job, "version": v}


class StepRequest(BaseModel):
    step: str


@app.post("/api/v1/internal/jobs/{job_id}/step", dependencies=_internal)
async def job_step(job_id: str, request: StepRequest) -> dict:
    """Record the running job's step; `cancel` true when a cancel was requested."""
    return {"cancel": not await asyncio.to_thread(intake.job_step, job_id, request.step)}


async def _running_job(job_id: str) -> dict:
    job = await asyncio.to_thread(intake.get_job, job_id)
    if job is None or job["state"] != "running":
        raise HTTPException(status_code=409, detail="no running job with this ID")
    return job


class IndexedRequest(BaseModel):
    chunks: int
    related: list[str]


@app.post("/api/v1/internal/jobs/{job_id}/indexed", dependencies=_internal)
async def job_indexed(job_id: str, request: IndexedRequest) -> dict:
    """The worker has written the version's chunks: decide the current version,
    delete the other versions if the push asked for it, finish the job."""
    job = await _running_job(job_id)
    current = await intake.complete_job(app.state.os_client, job, request.chunks, request.related)
    await asyncio.to_thread(lambda: _log_ingest(job, "indexed", chunks=request.chunks, **_job_detail(job)))
    return {"current": {"revision": current["revision"], "version": current["version"]} if current else None}


class FailedRequest(BaseModel):
    error: str
    cancelled: bool = False


@app.post("/api/v1/internal/jobs/{job_id}/failed", dependencies=_internal)
async def job_failed(job_id: str, request: FailedRequest) -> dict:
    """The job did not finish: its chunks removed, the error recorded."""
    job = await _running_job(job_id)
    await intake.fail_job(app.state.os_client, job, request.error, request.cancelled)
    await asyncio.to_thread(lambda: _log_ingest(
        job, "cancelled" if request.cancelled else "failed",
        error=None if request.cancelled else request.error[:1000], **_job_detail(job)))
    return {"state": "cancelled" if request.cancelled else "failed"}


@app.get("/api/v1/kbs/{kb}/stats")
async def kb_stats(kb: str, user: auth.User = Depends(caller("stats"))) -> stats.KbStats:
    """Chunk counts and size distribution of a knowledge base."""
    await _readable_kb(kb, user)
    return await stats.kb_stats(app.state.os_client, settings().index, kb)


# ── Admin: KBs, their groups and service tokens, local accounts ──────────────

_admin = [Depends(admin_user)]


class KbRequest(BaseModel):
    title: str = ""
    # What the reranker judges this KB's passages by; null: the deployment's
    # RERANK_INSTRUCTION. The request replaces both fields.
    rerank_instruction: str | None = None


class GroupsRequest(BaseModel):
    # Group DNs as the directory's `memberOf` names them; compared in lower case.
    groups: list[str]


@app.get("/api/v1/admin/kbs", dependencies=_admin)
async def admin_kbs() -> list[dict]:
    """Every KB with the groups that may read it."""
    return await asyncio.to_thread(kbs.list_kbs)


@app.get("/api/v1/admin/groups", dependencies=_admin)
async def admin_groups() -> dict:
    """Groups to choose from when granting access: those Lancy has seen (at
    logins, on KBs), and the directory's own when a lookup account is set.
    `directory` says whether the directory's were read ("read", "no lookup
    account", or the error)."""
    known = await asyncio.to_thread(kbs.known_groups)
    d = await asyncio.to_thread(directory.load)
    if not d.url or not d.search_bind_dn:
        return {"groups": known, "directory": "no lookup account"}
    try:
        found = await asyncio.to_thread(directory.groups, d)
    except (LDAPException, ValueError) as exc:
        logger.warning("directory groups not read: %s", type(exc).__name__)
        return {"groups": known, "directory": f"not read: {type(exc).__name__}"}
    return {"groups": sorted(set(known) | set(found)), "directory": "read"}


@app.get("/api/v1/admin/defaults", dependencies=_admin)
async def admin_defaults() -> dict:
    """The deployment's defaults that a KB's own settings replace."""
    return {"rerank_instruction": settings().rerank_instruction}


@app.put("/api/v1/admin/kbs/{kb}", dependencies=_admin)
async def admin_register_kb(kb: str, request: KbRequest) -> dict:
    """Create a KB (readable by nobody until it has groups), or change its
    title and reranker instruction."""
    await asyncio.to_thread(kbs.register, kb, request.title, request.rerank_instruction)
    return {"name": kb}


@app.put("/api/v1/admin/kbs/{kb}/groups", dependencies=_admin)
async def admin_kb_groups(kb: str, request: GroupsRequest) -> dict:
    """Replace the groups that may read the KB."""
    if not await asyncio.to_thread(kbs.set_groups, kb, request.groups):
        raise HTTPException(status_code=404, detail="no such KB")
    return {"name": kb, "groups": sorted({g.casefold() for g in request.groups})}


class TokenRequest(BaseModel):
    label: str = Field(min_length=1, max_length=100)
    # Every KB, present and future; or the KBs listed.
    all_kbs: bool = False
    kbs: list[str] = []
    scopes: list[str] = Field(min_length=1)


@app.get("/api/v1/admin/token-scopes", dependencies=_admin)
async def admin_token_scopes() -> list[dict]:
    """The endpoint scopes a token can hold; `available` false for planned endpoints."""
    return [{"scope": k, "available": v} for k, v in tokens.SCOPES.items()]


@app.get("/api/v1/admin/tokens", dependencies=_admin)
async def admin_tokens() -> list[dict]:
    """Every API token, without its secret."""
    return await asyncio.to_thread(tokens.list_tokens)


@app.post("/api/v1/admin/tokens", status_code=201)
async def admin_create_token(request: TokenRequest, user: auth.User = Depends(admin_user)) -> dict:
    """An API token with these KBs and scopes; the token is shown only in this response."""
    unknown = set(request.kbs) - {kb["name"] for kb in await asyncio.to_thread(kbs.list_kbs)}
    if unknown:
        raise HTTPException(status_code=422, detail=f"no such KBs: {', '.join(sorted(unknown))}")
    try:
        token_id, token = await asyncio.to_thread(tokens.create, request.label.strip(), request.all_kbs,
                                                  request.kbs, request.scopes, user.id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"id": token_id, "token": token}


@app.delete("/api/v1/admin/tokens/{token_id}", dependencies=_admin, status_code=204)
async def admin_delete_token(token_id: str) -> None:
    if not await asyncio.to_thread(tokens.delete, token_id):
        raise HTTPException(status_code=404, detail="no such token")


@app.get("/api/v1/admin/users", dependencies=_admin)
async def admin_users() -> list[dict]:
    """Every account with its groups (LDAP users' as of their last login)."""
    return await asyncio.to_thread(auth.list_users)


class LocalUserRequest(BaseModel):
    username: str
    password: str
    display_name: str = ""
    groups: list[str] = []
    is_admin: bool = False


@app.post("/api/v1/admin/users", dependencies=_admin, status_code=201)
async def admin_create_user(request: LocalUserRequest) -> dict:
    """A local account (development and the eval; needs LOCAL_LOGIN to log in)."""
    try:
        user_id = await asyncio.to_thread(
            auth.create_local_user, request.username, request.password, request.display_name, request.groups,
            request.is_admin,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"id": user_id}


@app.put("/api/v1/admin/users/{user_id}/groups", dependencies=_admin)
async def admin_user_groups(user_id: str, request: GroupsRequest) -> dict:
    """Replace a local account's groups; LDAP users' groups come from the directory."""
    if not await asyncio.to_thread(auth.set_local_groups, user_id, request.groups):
        raise HTTPException(status_code=404, detail="no such local account")
    return {"id": user_id, "groups": sorted({g.casefold() for g in request.groups})}


class UserStatusRequest(BaseModel):
    disabled: bool


@app.patch("/api/v1/admin/users/{user_id}", dependencies=_admin)
async def admin_user_status(user_id: str, request: UserStatusRequest) -> dict:
    """Disable an account (its sessions end at once) or enable it again."""
    if not await asyncio.to_thread(auth.set_disabled, user_id, request.disabled):
        raise HTTPException(status_code=404, detail="no such account")
    return {"id": user_id, "disabled": request.disabled}


# ── Admin: the directory users log in against (the setup page) ──────────────


class DebugSetting(BaseModel):
    on: bool


@app.get("/api/v1/admin/llm-debug", dependencies=_admin)
async def admin_llm_debug() -> DebugSetting:
    """Whether answer records keep the raw LLM exchange (lancy.debug)."""
    return DebugSetting(on=await asyncio.to_thread(debug.enabled))


@app.put("/api/v1/admin/llm-debug", dependencies=_admin)
async def admin_set_llm_debug(request: DebugSetting) -> DebugSetting:
    await asyncio.to_thread(debug.set_enabled, request.on)
    return request


class RetentionOut(BaseModel):
    policy: retention.Policy
    due: dict[str, int]            # what applying the policy now would remove
    last_run: dict | None          # {at, by, counts}


@app.get("/api/v1/admin/retention", dependencies=_admin)
async def admin_retention() -> RetentionOut:
    """The retention policy (lancy.retention), what it would remove now, its last run."""
    p = await asyncio.to_thread(retention.policy)
    return RetentionOut(policy=p, due=await asyncio.to_thread(retention.due, p),
                        last_run=await asyncio.to_thread(retention.last_run))


@app.post("/api/v1/admin/retention/due", dependencies=_admin)
async def admin_retention_due(request: retention.Policy) -> dict[str, int]:
    """What a policy would remove now, before it is saved."""
    return await asyncio.to_thread(retention.due, request)


@app.put("/api/v1/admin/retention", dependencies=_admin)
async def admin_set_retention(request: retention.Policy) -> RetentionOut:
    await asyncio.to_thread(retention.set_policy, request)
    return await admin_retention()


@app.post("/api/v1/admin/retention/apply")
async def admin_apply_retention(user: auth.User = Depends(admin_user)) -> RetentionOut:
    """Apply the saved policy now."""
    p = await asyncio.to_thread(retention.policy)
    await asyncio.to_thread(retention.apply, p, user.id, user.username)
    return await admin_retention()


@app.get("/api/v1/admin/stats", dependencies=_admin)
async def admin_stats(days: int = Query(30, ge=1, le=365)) -> dict:
    """Usage over the last `days` days (answers, logins, ingestion; lancy.usage),
    the app database's size, and per KB its documents and chunks in the index."""
    result = await asyncio.to_thread(usage.usage, days)
    result["index"] = await stats.index_overview(app.state.os_client, settings().index)
    return result


@app.get("/api/v1/admin/events", dependencies=_admin)
async def admin_events(
    kind: Literal["login", "ingest"] | None = None, outcome: str | None = None, kb: str | None = None,
    days: int | None = Query(None, ge=1), limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
) -> dict:
    """The event log, newest first: logins and ingestion results (lancy.events),
    filtered by kind, outcome, KB and the last so many days."""
    return await asyncio.to_thread(events.query, kind, outcome, kb, days, limit, offset)


class DirectorySettings(BaseModel):
    """How users log in (lancy.directory.Directory): the method, and the
    fields of each; secrets stay in the environment."""
    method: Literal["ldap", "oidc"] = "ldap"
    admin_group: str | None = None
    ca_pem: str | None = None
    url: str | None = None
    bind_template: str = "{username}"
    base_dn: str = ""
    user_attribute: str = "sAMAccountName"
    display_name_attribute: str = "displayName"
    search_bind_dn: str | None = None
    timeout_s: int = Field(default=10, ge=1, le=120)
    oidc_issuer: str | None = None
    oidc_client_id: str = ""
    oidc_scopes: str = "openid profile email"
    oidc_username_claim: str = "preferred_username"
    oidc_display_name_claim: str = "name"
    oidc_groups_claim: str = "groups"
    oidc_admin_group: str | None = None
    oidc_ca_pem: str | None = None
    public_url: str | None = None


class DirectoryOut(DirectorySettings):
    # Secrets are never saved or shown: only whether the environment has
    # them (LDAP_SEARCH_BIND_PASSWORD, OIDC_CLIENT_SECRET).
    search_bind_password_set: bool
    oidc_client_secret_set: bool
    local_login: bool
    # Where the OIDC provider sends users back to; registered there.
    redirect_uri: str


class DirectoryTestRequest(BaseModel):
    settings: DirectorySettings
    username: str
    password: str


def _directory(request: DirectorySettings) -> directory.Directory:
    return directory.Directory(**request.model_dump())


@app.get("/api/v1/admin/directory", dependencies=_admin)
async def admin_directory() -> DirectoryOut:
    """The login settings in use: the environment's, overlaid by the saved ones."""
    d = await asyncio.to_thread(directory.load)
    s = settings()
    return DirectoryOut(**asdict(d), search_bind_password_set=s.ldap_search_bind_password is not None,
                        oidc_client_secret_set=s.oidc_client_secret is not None, local_login=s.local_login,
                        redirect_uri=d.redirect_uri())


@app.put("/api/v1/admin/directory", dependencies=_admin)
async def admin_save_directory(request: DirectorySettings) -> DirectoryOut:
    """Save the login settings; they apply from the next login. Fields the
    request leaves out keep their values, so the other method's settings
    stay when an admin switches. Refused while a field of the chosen method
    could not work (422, detail by field)."""
    d = await asyncio.to_thread(directory.load)
    for name in request.model_fields_set:
        setattr(d, name, getattr(request, name))
    if problems := d.problems():
        raise HTTPException(status_code=422, detail=directory.describe(problems))
    await asyncio.to_thread(directory.save, d)
    return await admin_directory()


@app.post("/api/v1/admin/directory/check", dependencies=_admin)
async def admin_check_directory(request: DirectorySettings) -> list[dict]:
    """The settings, unsaved, tried without any user, step by step ({step, ok,
    detail}; ok null for a step not run). LDAP: settings, connection,
    lookup account, base DN, admin group. OIDC: settings, discovery, client."""
    d = _directory(request)
    return await asyncio.to_thread(directory.check if d.method == "ldap" else oidc.check, d)


@app.post("/api/v1/admin/directory/test", dependencies=_admin)
async def admin_test_directory(request: DirectoryTestRequest) -> list[dict]:
    """An LDAP login with these settings, unsaved, as a test user: bind,
    entry, groups, admin group. Proves the bind name template and the groups."""
    name = auth.normalize_username(request.username)
    if name is None:
        raise HTTPException(status_code=422, detail="not a usable user name")
    return await asyncio.to_thread(directory.test_login, _directory(request.settings), name, request.password)


@app.post("/api/v1/admin/directory/oidc-test", dependencies=_admin)
async def admin_start_oidc_test(request: DirectorySettings, user: auth.User = Depends(current_user)) -> dict:
    """Start a test login at the OIDC provider with these settings, unsaved:
    the browser opens `url`; after the provider, the callback keeps the result
    (`GET /api/v1/admin/directory/oidc-test/{state}`) and creates no session."""
    try:
        url = await asyncio.to_thread(oidc.start, _directory(request), user.id)
    except (oidc.LoginError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=422, detail=str(exc) or type(exc).__name__) from exc
    return {"url": url}


@app.get("/api/v1/admin/directory/oidc-test/{state}", dependencies=_admin)
async def admin_oidc_test_result(state: str, user: auth.User = Depends(current_user)) -> dict:
    """The result of a test login this admin started: {done, steps}."""
    p = await asyncio.to_thread(oidc.pending, state)
    if p is None or p["test_by"] != user.id:
        raise HTTPException(status_code=404, detail="no such test login, or it has expired")
    return {"done": p["result"] is not None, "steps": p["result"] or []}


# ── Login through an OIDC provider (lancy.oidc) ──────────────────────────────


@app.get("/api/v1/auth/methods")
async def login_methods() -> dict:
    """How the login page lets users in: the method ("ldap": user name and
    password; "oidc": a button to the provider), and whether local accounts
    may log in with a password besides it."""
    d = await asyncio.to_thread(directory.load)
    return {"method": d.method, "local_login": settings().local_login}


@app.get("/api/v1/auth/oidc/login")
async def oidc_login_start() -> RedirectResponse:
    """Send the browser to the OIDC provider."""
    d = await asyncio.to_thread(directory.load)
    if d.method != "oidc":
        raise HTTPException(status_code=404, detail="login through an OIDC provider is not set up")
    try:
        url = await asyncio.to_thread(oidc.start, d)
    except (oidc.LoginError, httpx.HTTPError) as exc:
        logger.error("OIDC login not started: %s", exc)
        return RedirectResponse("/login?error=oidc", status_code=303)
    return RedirectResponse(url, status_code=303)


@app.get("/api/v1/auth/oidc/callback")
async def oidc_callback(http: Request, state: str = "", code: str = "", error: str = "") -> RedirectResponse:
    """Where the OIDC provider sends the browser back to. A real login gets a
    session and lands on the chat; a test login keeps its result and lands
    on the page that reports it. Every login is logged."""
    address = http.client.host if http.client else None
    p = await asyncio.to_thread(oidc.pending, state) if state else None
    if p is None:
        await asyncio.to_thread(lambda: events.record("login", "failed", address=address,
                                                      detail={"method": "oidc", "error": "unknown or expired state"}))
        return RedirectResponse("/login?error=oidc", status_code=303)
    test = p["test_by"] is not None
    d = p["settings"] if test else await asyncio.to_thread(directory.load)
    steps = directory.Steps(["provider", "token", "user", "groups", "admin group"], frozenset({"admin group"}))
    try:
        if error:
            raise oidc.LoginError(f"the provider answered {error!r}")
        steps.ok("signed in at the provider")
        found = await asyncio.to_thread(oidc.finish, d, p, code)
        steps.ok(f"ID token checked; claims: {', '.join(found['claims'])}")
    except (oidc.LoginError, httpx.HTTPError) as exc:
        detail = str(exc) or type(exc).__name__
        if test:
            await asyncio.to_thread(oidc.keep_result, state, steps.fail(detail))
            return RedirectResponse(f"/admin/oidc-test?state={state}", status_code=303)
        await asyncio.to_thread(oidc.forget, state)
        await asyncio.to_thread(lambda: events.record("login", "failed", address=address,
                                                      detail={"method": "oidc", "error": detail}))
        logger.warning("OIDC login failed: %s", detail)
        return RedirectResponse("/login?error=oidc", status_code=303)
    if test:
        steps.ok(f"{found['username']} ({found['display_name']})")
        if found["groups"]:
            steps.ok(f"{len(found['groups'])} groups: {', '.join(found['groups'][:5])}"
                     f"{', …' if len(found['groups']) > 5 else ''}")
        else:
            steps.fail(f"no groups in the {d.oidc_groups_claim!r} claim; without groups the user reads no KB")
        if len(steps.steps) == 4:
            if d.oidc_admin_group:
                member = d.oidc_admin_group.casefold() in found["groups"]
                steps.add(member, "the test user is in it" if member else "the test user is not in it")
            else:
                steps.skip("none set: only local accounts administer Lancy")
        await asyncio.to_thread(oidc.keep_result, state, steps.steps)
        return RedirectResponse(f"/admin/oidc-test?state={state}", status_code=303)
    await asyncio.to_thread(oidc.forget, state)
    session = await asyncio.to_thread(auth.oidc_login, found["username"], found["display_name"], found["groups"],
                                      d.oidc_admin_group)
    if session is None:
        await asyncio.to_thread(lambda: events.record("login", "failed", username=found["username"], address=address,
                                                      detail={"method": "oidc", "error": "account disabled"}))
        return RedirectResponse("/login?error=disabled", status_code=303)
    token, user_id = session
    await asyncio.to_thread(lambda: events.record("login", "success", user_id=user_id, username=found["username"],
                                                  address=address, detail={"method": "oidc"}))
    s = settings()
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(SESSION_COOKIE, token, max_age=int(s.session_hours * 3600), httponly=True,
                        secure=s.cookie_secure, samesite="lax")
    return response
