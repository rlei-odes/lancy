"""Answers: one-off (`/answer`), and conversations with their turns, also
streamed as server-sent events; answer records."""

import asyncio
import logging
from collections.abc import AsyncIterable

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field

from lancy import answering, auth, conversations, filters, kbs, records
from lancy.answer import TokenLimitReached
from lancy.deps import caller, current_user, kb_filter, readable_kb
from lancy.filters import Filters

logger = logging.getLogger("lancy.routes.chat")

router = APIRouter()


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



@router.post("/api/v1/answer")
async def answer_question(request: AnswerRequest, user: auth.User = Depends(caller("answer"))) -> answering.AnswerResponse:
    """Answer a question from the KB: retrieve and rerank, then the LLM writes
    claims, each cited by source handle and verbatim quote. Stateless: the
    answer is not part of a conversation."""
    await readable_kb(request.kb, user)
    metadata = await kb_filter(request.kb, request.filters)
    return await answering.run(user, request.kb, request.question, request.agent, request.include_superseded,
                               metadata=metadata)


class ConversationRequest(BaseModel):
    kb: str
    # Metadata filter of every turn, fixed with the conversation.
    filters: Filters = {}


class ConversationOut(BaseModel):
    id: str
    kb: str
    title: str  # the first question until renamed; empty before it
    created_at: str
    updated_at: str  # the last turn
    turns: int
    filters: dict = {}  # the metadata filter of every turn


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


async def _conversation(conversation_id: str, user: auth.User) -> dict:
    """The user's own conversation on a KB they may read; 404 for any other."""
    readable = {kb["name"] for kb in await asyncio.to_thread(kbs.readable, user)}
    found = await asyncio.to_thread(conversations.get, user.id, conversation_id, readable)
    if found is None:
        raise HTTPException(status_code=404, detail="no such conversation")
    return found


async def _owned_conversation(conversation_id: str, user: auth.User = Depends(current_user)) -> dict:
    return await _conversation(conversation_id, user)


@router.get("/api/v1/conversations")
async def list_conversations(user: auth.User = Depends(current_user)) -> list[ConversationOut]:
    """The user's conversations with at least one answer, the most recent first."""
    readable = {kb["name"] for kb in await asyncio.to_thread(kbs.readable, user)}
    return [ConversationOut(**c) for c in await asyncio.to_thread(conversations.list_for, user.id, readable)]


@router.post("/api/v1/conversations", status_code=201)
async def create_conversation(request: ConversationRequest, user: auth.User = Depends(current_user)) -> ConversationOut:
    """A new conversation on one KB and under one metadata filter, both fixed for all its turns."""
    await readable_kb(request.kb, user)
    metadata = await kb_filter(request.kb, request.filters)
    return ConversationOut(**await asyncio.to_thread(conversations.create, user.id, request.kb,
                                                     filters.dump(metadata) or None))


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
    earlier = await records.for_conversation(conversation_id)
    try:
        return await answering.run(user, c["kb"], request.question, request.agent, request.include_superseded,
                                   conversation_id, earlier, metadata=filters.load(c["filters"]))
    finally:
        # A failed turn is recorded as well, and counts as one.
        await asyncio.to_thread(conversations.turn_added, conversation_id, request.question)


# Answers still running after their client left; kept so they finish and are
# recorded.
_running: set[asyncio.Task] = set()


def running_answers() -> list[asyncio.Task]:
    """Streamed answers still being written, for the API's shutdown."""
    return list(_running)


def _no_transform(response: Response) -> None:
    """Proxies must pass the events on as they come: compressing middleware
    (Next.js's among them) holds a gzipped stream back until it ends. Set in a
    dependency, since a streaming route's own body runs after the headers."""
    response.headers["Cache-Control"] = "no-transform"


@router.post("/api/v1/conversations/{conversation_id}/answer/stream", response_class=EventSourceResponse,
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
    as the JSON route returns it) or "error" (detail; the turn is recorded
    as failed). The answer runs to the end and is recorded even if the
    client leaves. The conversation is
    checked by a dependency, so a refusal comes before the stream starts."""
    earlier = await records.for_conversation(conversation_id)
    queue: asyncio.Queue[ServerSentEvent | None] = asyncio.Queue()

    async def emit(event: str, data: dict) -> None:
        await queue.put(ServerSentEvent(event=event, data=data))

    async def run() -> None:
        try:
            try:
                result = await answering.run(user, c["kb"], request.question, request.agent,
                                             request.include_superseded, conversation_id, earlier, emit,
                                             filters.load(c["filters"]))
            finally:
                # A failed turn is recorded as well, and counts as one.
                await asyncio.to_thread(conversations.turn_added, conversation_id, request.question)
            await emit("answer", result.model_dump())
        except TokenLimitReached:
            logger.exception("answer in a conversation failed")
            await emit("error", {"detail": "the answer reached the token limit, ANSWER_MAX_TOKENS"})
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
