"""Answers: one-off (`/answer`), and conversations with their turns, also
streamed as server-sent events; answer records."""

import asyncio
import logging
from collections.abc import AsyncIterable

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field

from lancy import answer, answering, auth, clients, conversations, entities, filters, kbs, records, scope, search
from lancy.answer import TokenLimitReached
from lancy.config import settings
from lancy.deps import caller, current_user, kb_filter, readable_kb
from lancy.filters import Filters

logger = logging.getLogger("lancy.routes.chat")

router = APIRouter()


class EntityScopeRef(BaseModel):
    type: str
    key: str
    label: str | None = None
    type_label: str | None = None


class AnswerRequest(BaseModel):
    question: str = Field(min_length=1)
    kb: str
    # Also answer from superseded and invalid versions of pushed documents;
    # their citations are marked.
    include_superseded: bool = False
    # The LLM may search again for what the first passages lack (lancy.agent);
    # being measured before it becomes the default.
    agent: bool = False
    # Metadata filter: only fields the KB offers (GET /api/v1/kbs/{kb}/filters).
    filters: Filters = {}
    # Optional master-data entity scope (ADR 0005).
    entities: list[EntityScopeRef] = Field(default=[], max_length=entities.MAX_SCOPE_ENTITIES)
    include_entity_mentions: bool = False
    # The answer's thinking level, one of LLM_THINKING_LEVELS; none: the deployment's default.
    thinking: str | None = None



@router.post("/api/v1/answer")
async def answer_question(request: AnswerRequest, user: auth.User = Depends(caller("answer"))) -> answering.AnswerResponse:
    """Answer a question from the KB: retrieve and rerank, then the LLM writes
    claims, each cited by source handle and verbatim quote. Stateless: the
    answer is not part of a conversation."""
    await readable_kb(request.kb, user)
    _thinking(request.thinking)
    metadata = await kb_filter(request.kb, request.filters)
    try:
        resolved_entities = (
            await asyncio.to_thread(entities.resolve_scope, [e.model_dump() for e in request.entities])
            if request.entities
            else []
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return await answering.run(user, request.kb, request.question, request.agent, request.include_superseded,
                               metadata=metadata, thinking=request.thinking,
                               entity_refs=resolved_entities or None,
                               include_entity_mentions=request.include_entity_mentions)


def _thinking(level: str | None) -> None:
    """A chosen thinking level must be one the model offers; 422 for any other."""
    if level is not None and level not in answer.thinking_levels():
        offered = ", ".join(answer.thinking_levels()) or "none (the model has no thinking levels)"
        raise HTTPException(status_code=422, detail=f"no thinking level {level!r}; offered: {offered}")


class ConversationRequest(BaseModel):
    kb: str
    # Metadata filter of every turn, fixed with the conversation.
    filters: Filters = {}
    # Document scope: every turn answered from these documents (`doc`) alone,
    # read whole when they fit, else searched (lancy.scope). Not with `filters`.
    documents: list[str] = Field(default=[], max_length=scope.MAX_DOCUMENTS)
    # Master-data entity scope (ADR 0005): every turn scoped to these objects.
    entities: list[EntityScopeRef] = Field(default=[], max_length=entities.MAX_SCOPE_ENTITIES)
    include_entity_mentions: bool = False


class ConversationOut(BaseModel):
    id: str
    kb: str
    title: str  # the first question until renamed; empty before it
    created_at: str
    updated_at: str  # the last turn
    turns: int
    filters: dict = {}  # the metadata filter of every turn
    documents: list[str] = []  # the document scope; empty: the whole KB
    entities: list[EntityScopeRef] = []  # master-data entity scope (ADR 0005)
    include_entity_mentions: bool = False


class ConversationTurns(ConversationOut):
    answers: list[answering.AnswerResponse]  # oldest first


class RenameRequest(BaseModel):
    title: str = Field(min_length=1, max_length=conversations.TITLE_CHARS)


class TurnRequest(BaseModel):
    question: str = Field(min_length=1)
    include_superseded: bool = False
    # On the first turn: the LLM may search again for what the first passages
    # lack. A follow-up always goes through the agent loop, which decides
    # whether the previous turn's passages suffice.
    agent: bool = False
    # The answer's thinking level, one of LLM_THINKING_LEVELS; none: the deployment's default.
    thinking: str | None = None
    # An open follow-up (docs/adr/0002-open-follow-ups.md): written freely as
    # Markdown from the previous answer and its sources, without a search;
    # only after an answered turn.
    open: bool = False


async def _open_allowed(conversation_id: str, request: TurnRequest) -> None:
    """An open follow-up needs an earlier answer to work from; 422 without one."""
    if request.open and not [r for r in await records.for_conversation(conversation_id)
                             if r["status"] not in ("failed", "stopped")]:
        raise HTTPException(status_code=422, detail="an open follow-up needs an earlier answer to work from")


async def _conversation(conversation_id: str, user: auth.User) -> dict:
    """The user's own conversation on a KB they may read; 404 for any other."""
    readable = {kb["name"] for kb in await asyncio.to_thread(kbs.readable, user)}
    found = await asyncio.to_thread(conversations.get, user.id, conversation_id, readable)
    if found is None:
        raise HTTPException(status_code=404, detail="no such conversation")
    return found


@router.get("/api/v1/conversations")
async def list_conversations(user: auth.User = Depends(current_user)) -> list[ConversationOut]:
    """The user's conversations with at least one answer, the most recent first."""
    readable = {kb["name"] for kb in await asyncio.to_thread(kbs.readable, user)}
    return [ConversationOut(**c) for c in await asyncio.to_thread(conversations.list_for, user.id, readable)]


@router.post("/api/v1/conversations", status_code=201)
async def create_conversation(request: ConversationRequest, user: auth.User = Depends(current_user)) -> ConversationOut:
    """A new conversation on one KB, under one metadata filter or scoped to
    chosen documents of the KB, fixed for all its turns. 422 for a scope with
    a filter, or naming a document the KB does not have."""
    await readable_kb(request.kb, user)
    metadata = await kb_filter(request.kb, request.filters)
    documents = list(dict.fromkeys(request.documents))
    if documents and metadata:
        raise HTTPException(status_code=422, detail="a conversation has a document scope or a filter, not both")
    if documents and request.entities:
        raise HTTPException(status_code=422, detail="a conversation has a document scope or an entity scope, not both")
    for doc in documents:
        if not await search.has_document(clients.os_client, settings().index, request.kb, doc):
            raise HTTPException(status_code=422, detail=f"the knowledge base has no document {doc!r}")
    try:
        resolved_entities = (
            await asyncio.to_thread(entities.resolve_scope, [e.model_dump() for e in request.entities])
            if request.entities
            else []
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ConversationOut(**await asyncio.to_thread(
        conversations.create,
        user.id,
        request.kb,
        filters.dump(metadata) or None,
        documents,
        resolved_entities or None,
        request.include_entity_mentions,
    ))


@router.get("/api/v1/conversations/{conversation_id}")
async def get_conversation(conversation_id: str, user: auth.User = Depends(current_user)) -> ConversationTurns:
    """A conversation with every answer in it."""
    c = await _conversation(conversation_id, user)
    answers = [answering.from_record(r) for r in await records.for_conversation(conversation_id)]
    return ConversationTurns(**c, turns=len(answers), answers=answers)


@router.patch("/api/v1/conversations/{conversation_id}")
async def rename_conversation(
    conversation_id: str, request: RenameRequest, user: auth.User = Depends(current_user)
) -> dict:
    await _conversation(conversation_id, user)
    title = " ".join(request.title.split())
    if not title:
        raise HTTPException(status_code=422, detail="the title is empty")
    await asyncio.to_thread(conversations.rename, conversation_id, title)
    return {"renamed": conversation_id}


@router.delete("/api/v1/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: str, user: auth.User = Depends(current_user)) -> None:
    """Hide the conversation; its answer records stay."""
    await _conversation(conversation_id, user)
    await asyncio.to_thread(conversations.delete, conversation_id)


@router.post("/api/v1/conversations/{conversation_id}/answer")
async def answer_in_conversation(
    conversation_id: str, request: TurnRequest, user: auth.User = Depends(current_user)
) -> answering.AnswerResponse:
    """The next turn: answered from the conversation's KB; a follow-up sees the
    earlier turns and starts from the previous turn's passages."""
    c = await _conversation(conversation_id, user)
    _thinking(request.thinking)
    await _open_allowed(conversation_id, request)
    _not_running(conversation_id)

    async def run() -> answering.AnswerResponse:
        earlier = await records.for_conversation(conversation_id)
        try:
            return await answering.run(user, c["kb"], request.question, request.agent, request.include_superseded,
                                       conversation_id, earlier, metadata=filters.load(c["filters"]),
                                       documents=c["documents"], thinking=request.thinking, open_followup=request.open,
                                       entity_refs=c["entities"] or None,
                                       include_entity_mentions=c["include_entity_mentions"])
        finally:
            # A failed turn is recorded as well, and counts as one.
            await asyncio.to_thread(conversations.turn_added, conversation_id, request.question)

    task = asyncio.create_task(run())
    _running[conversation_id] = task
    task.add_done_callback(
        lambda done: _running.pop(conversation_id, None) if _running.get(conversation_id) is done else None
    )
    return await task


# Streamed answers being written, by conversation: one at a time in each.
# Kept so an answer finishes and is recorded after its client left, and so
# it can be stopped.
_running: dict[str, asyncio.Task] = {}
# Of those, the signal to stop searching and write the answer (`/answer/now`).
_enough: dict[str, asyncio.Event] = {}


def running_answers() -> list[asyncio.Task]:
    """Streamed answers still being written, for the API's shutdown."""
    return list(_running.values())


def _not_running(conversation_id: str) -> None:
    """A conversation's next turn waits for the one being written."""
    if conversation_id in _running:
        raise HTTPException(status_code=409, detail="an answer is still being written in this conversation")


def _no_transform(response: Response) -> None:
    """Proxies must pass the events on as they come: compressing middleware
    (Next.js's among them) holds a gzipped stream back until it ends. Set in a
    dependency, since a streaming route's own body runs after the headers."""
    response.headers["Cache-Control"] = "no-transform"


async def _start_stream(
    conversation_id: str, request: TurnRequest, user: auth.User = Depends(current_user),
) -> asyncio.Queue[ServerSentEvent | None]:
    """Check the conversation and start the answer task before the SSE headers
    are sent, so 404/409 come back as HTTP errors and two simultaneous posts
    cannot both start a turn."""
    c = await _conversation(conversation_id, user)
    _thinking(request.thinking)
    await _open_allowed(conversation_id, request)
    _not_running(conversation_id)
    queue: asyncio.Queue[ServerSentEvent | None] = asyncio.Queue()
    enough = asyncio.Event()

    async def emit(event: str, data: dict) -> None:
        await queue.put(ServerSentEvent(event=event, data=data))

    async def run() -> None:
        earlier_ids: set[str] | None = None
        try:
            earlier = await records.for_conversation(conversation_id)
            earlier_ids = {r["id"] for r in earlier}
            try:
                result = await answering.run(user, c["kb"], request.question, request.agent,
                                             request.include_superseded, conversation_id, earlier, emit,
                                             filters.load(c["filters"]), documents=c["documents"],
                                             thinking=request.thinking, open_followup=request.open, enough=enough,
                                             entity_refs=c["entities"] or None,
                                             include_entity_mentions=c["include_entity_mentions"])
            finally:
                # A failed turn is recorded as well, and counts as one.
                await asyncio.to_thread(conversations.turn_added, conversation_id, request.question)
            await emit("answer", result.model_dump())
        except asyncio.CancelledError:
            # Stopped: the turn as answering.run recorded it, never an earlier turn.
            latest = (await records.for_conversation(conversation_id))[-1:] if earlier_ids is not None else []
            if latest and latest[0]["id"] not in earlier_ids and latest[0]["status"] == "stopped":
                await emit("stopped", answering.from_record(latest[0]).model_dump())
            else:
                await emit("error", {"detail": "the answer was stopped"})
            raise
        except TokenLimitReached as exc:
            logger.exception("answer in a conversation failed")
            await emit("error", {"detail": f"the answer reached the token limit, {exc.setting}"})
        except Exception as exc:
            logger.exception("answer in a conversation failed")
            reason = answering.failure(exc)
            detail = reason if reason != type(exc).__name__ else f"the answer failed ({reason})"
            await emit("error", {"detail": detail})
        finally:
            await queue.put(None)

    task = asyncio.create_task(run())
    _running[conversation_id] = task
    _enough[conversation_id] = enough

    def ended(done: asyncio.Task) -> None:
        if _running.get(conversation_id) is done:
            del _running[conversation_id]
        if _enough.get(conversation_id) is enough:
            del _enough[conversation_id]

    task.add_done_callback(ended)
    return queue


@router.post("/api/v1/conversations/{conversation_id}/answer/stream", response_class=EventSourceResponse,
          dependencies=[Depends(_no_transform)])
async def stream_in_conversation(
    queue: asyncio.Queue[ServerSentEvent | None] = Depends(_start_stream),
) -> AsyncIterable[ServerSentEvent]:
    """The next turn, as server-sent events while it is answered: "search"
    (a search starts: query, by), "step" (it returned: as in `steps`),
    "agent" (an LLM turn of the agent, as it starts and every 1.5 s: turn,
    tokens of all turns so far, searches it took and may take), "parts" (the
    agent's check), "sources" (the passages the answer is
    written from, by handle), "phase" (the model thinking, with its tokens
    so far, every 1.5 s, then writing), "text" (an open follow-up's Markdown
    as written, piece by piece), "claim" (each claim as generated: layout, text,
    citations without the quote check), then "answer" (the whole response,
    as the JSON route returns it), "stopped" (the turn as recorded when
    stopped: `/answer/stop`) or "error" (detail; the turn is recorded as
    failed). The answer runs to the end and is recorded even if the client
    leaves. The conversation is checked by a dependency, so a refusal comes
    before the stream starts; 409 while another answer is being written in
    it."""
    while (event := await queue.get()) is not None:
        yield event


@router.post("/api/v1/conversations/{conversation_id}/answer/stop", status_code=204)
async def stop_answer(conversation_id: str, user: auth.User = Depends(current_user)) -> None:
    """Stop the answer being written in the conversation: the LLM call is
    cancelled, and the turn is recorded with status "stopped" and the claims
    complete until then. Returns once it is recorded; its stream ends with a
    "stopped" event. 404 when no answer is being written."""
    await _conversation(conversation_id, user)
    task = _running.get(conversation_id)
    if task is None:
        raise HTTPException(status_code=404, detail="no answer is being written in this conversation")
    if not task.cancelling():
        task.cancel()
    await asyncio.wait({task})


@router.post("/api/v1/conversations/{conversation_id}/answer/now", status_code=204)
async def answer_now(conversation_id: str, user: auth.User = Depends(current_user)) -> None:
    """End the agent's search in the answer being streamed: it is written from
    the passages found so far (`agent.exit_reason` "user"). Without effect
    once the answer is being written. 404 when none is being streamed."""
    await _conversation(conversation_id, user)
    enough = _enough.get(conversation_id)
    if enough is None:
        raise HTTPException(status_code=404, detail="no answer is being written in this conversation")
    enough.set()


async def _record(answer_id: str, user: auth.User) -> dict:
    """An answer record the caller may see: an admin any (the audit trail);
    a user their own, while they may still read its KB, as its passages
    quote the KB's documents."""
    record = await records.get(answer_id)
    if record is not None and (user.is_admin or (record["user_id"] == user.id
                                                 and await asyncio.to_thread(kbs.can_read, user, record["kb"]))):
        return record
    raise HTTPException(status_code=404, detail="no answer record with this ID")


@router.get("/api/v1/answers/{answer_id}")
async def answer_record(answer_id: str, user: auth.User = Depends(current_user)) -> dict:
    """The stored record of an answer: question, claims, every passage shown,
    model, prompt version, timings. The asking user's own, or any for an admin."""
    return await _record(answer_id, user)


class AnswerView(BaseModel):
    kb: str
    conversation_id: str | None
    answer: answering.AnswerResponse


@router.get("/api/v1/answers/{answer_id}/view")
async def answer_view(answer_id: str, user: auth.User = Depends(current_user)) -> AnswerView:
    """An answer as the chat shows it, with its KB and conversation: what the
    citation viewer opens. The asking user's own, or any for an admin."""
    record = await _record(answer_id, user)
    return AnswerView(kb=record["kb"], conversation_id=record["conversation_id"], answer=answering.from_record(record))
