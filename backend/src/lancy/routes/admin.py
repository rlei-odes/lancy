"""Administration: KBs and their groups, API tokens, accounts, the LLM-debug
switch, the LLM, retrieval settings, data retention, document sources and the
originals cache, the intake queue, statistics and the event log."""

import asyncio
import logging
from datetime import UTC, datetime
from importlib.metadata import version
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from ldap3.core.exceptions import LDAPException
from pydantic import BaseModel, Field

from lancy import (
    answer,
    auth,
    clients,
    db,
    debug,
    directory,
    entities,
    entity_linker,
    entity_queue,
    entity_summary,
    events,
    filters,
    intake,
    kbs,
    llm_settings,
    originals,
    parsing,
    retention,
    retrieval_settings,
    stats,
    tokens,
    usage,
)
from lancy.config import settings
from lancy.deps import ADMIN, admin_user
from lancy.filters import KbFilter

logger = logging.getLogger("lancy.routes.admin")

router = APIRouter()

# When this API process started: its uptime in the statistics.
_STARTED_AT = datetime.now(UTC)


class KbRequest(BaseModel):
    title: str = ""
    # What the reranker judges this KB's passages by; null: the deployment's
    # RERANK_INSTRUCTION. The request replaces both fields.
    rerank_instruction: str | None = None


class GroupsRequest(BaseModel):
    # Group DNs as the directory's `memberOf` names them; compared in lower case.
    groups: list[str]


@router.get("/api/v1/admin/kbs", dependencies=ADMIN)
async def admin_kbs() -> list[dict]:
    """Every KB with the groups that may read it."""
    return await asyncio.to_thread(kbs.list_kbs)


@router.get("/api/v1/admin/groups", dependencies=ADMIN)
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


@router.get("/api/v1/admin/defaults", dependencies=ADMIN)
async def admin_defaults() -> dict:
    """The deployment's defaults that a KB's own settings replace, and the
    document sources a KB can fetch its originals from (lancy.originals)."""
    return {"rerank_instruction": settings().rerank_instruction,
            "document_sources": [{"name": s["name"], "title": s["title"]} for s in originals.describe()]}


@router.put("/api/v1/admin/kbs/{kb}", dependencies=ADMIN)
async def admin_register_kb(kb: str, request: KbRequest) -> dict:
    """Create a KB (readable by nobody until it has groups), or change its
    title and reranker instruction."""
    try:
        await asyncio.to_thread(kbs.register, kb, request.title, request.rerank_instruction)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"name": kb}


@router.delete("/api/v1/admin/kbs/{kb}")
async def admin_delete_kb(kb: str, user: auth.User = Depends(admin_user)) -> dict:
    """Delete a KB with its chunks, intake records, pushed files and batch
    jobs; its conversations and answer records stay as the audit trail
    (lancy.kbs.delete). 409 while an ingest or batch job on it is queued or
    running. Logged."""
    try:
        removed = await kbs.delete(clients.os_client, kb)
    except kbs.KbBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if removed is None:
        raise HTTPException(status_code=404, detail="no such KB")
    await asyncio.to_thread(events.record, "admin", "kb_deleted", user_id=user.id, username=user.username, kb=kb,
                            detail=removed)
    return {"name": kb} | removed


class DeleteDocumentsRequest(BaseModel):
    # As `doc` names them in the lists of the KB's documents.
    docs: list[str] = Field(min_length=1)


@router.post("/api/v1/admin/kbs/{kb}/documents/delete")
async def admin_delete_documents(kb: str, request: DeleteDocumentsRequest, user: auth.User = Depends(admin_user)) -> dict:
    """Delete chosen documents of a KB at once: pushed versions (their records
    stay as tombstones, queued and running jobs are cancelled) and documents
    the corpus ingest loaded. The chosen ones only: what is pushed meanwhile
    stays. Logged as one event."""
    if not await asyncio.to_thread(kbs.exists, kb):
        raise HTTPException(status_code=404, detail="no such KB")
    removed = await intake.delete_documents(clients.os_client, kb, request.docs)
    await asyncio.to_thread(events.record, "admin", "documents_deleted", user_id=user.id, username=user.username, kb=kb,
                            detail=removed)
    return removed


@router.get("/api/v1/admin/kbs/{kb}/reindex", dependencies=ADMIN)
async def admin_reindex_preview(kb: str) -> dict[str, dict[str, int]]:
    """What `POST /api/v1/kbs/{kb}/reindex` would work from, for the outdated
    and failed versions (`outdated`) and for all: how many from the cached
    parse (`parsed`), parsed again from the file (`file`), fetched from the
    document source first (`fetch`), or not at all (`missing`)."""
    return await asyncio.to_thread(intake.reindex_preview, kb, parsing.profile_id(parsing.profile()))


@router.put("/api/v1/admin/kbs/{kb}/groups", dependencies=ADMIN)
async def admin_kb_groups(kb: str, request: GroupsRequest) -> dict:
    """Replace the groups that may read the KB."""
    if not await asyncio.to_thread(kbs.set_groups, kb, request.groups):
        raise HTTPException(status_code=404, detail="no such KB")
    return {"name": kb, "groups": sorted({g.casefold() for g in request.groups})}


@router.get("/api/v1/admin/kbs/{kb}/fields", dependencies=ADMIN)
async def admin_kb_fields(kb: str) -> dict:
    """The metadata fields the KB could offer as filters, each with the number
    of current documents that carry it, and the KB's current documents."""
    if not await asyncio.to_thread(kbs.exists, kb):
        raise HTTPException(status_code=404, detail="no such KB")
    return await filters.candidates(clients.os_client, settings().index, kb)


class FiltersRequest(BaseModel):
    # In the order the UI shows them; `required`: a push must carry the field;
    # `last_years`: new inquiries start with the last so many years of this date.
    filters: list[KbFilter]


@router.put("/api/v1/admin/kbs/{kb}/filters", dependencies=ADMIN)
async def admin_kb_filters(kb: str, request: FiltersRequest) -> dict:
    """Replace the metadata fields the KB offers as filters. Conversations
    keep the filter they were started with."""
    try:
        found = await asyncio.to_thread(kbs.set_filters, kb, request.filters)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not found:
        raise HTTPException(status_code=404, detail="no such KB")
    return {"name": kb, "filters": [f.model_dump() for f in request.filters]}


class DocumentSourceRequest(BaseModel):
    # A source of DOCUMENT_SOURCES by name; null: the KB keeps its pushed files.
    source: str | None = None


@router.put("/api/v1/admin/kbs/{kb}/document-source")
async def admin_kb_document_source(kb: str, request: DocumentSourceRequest,
                                   user: auth.User = Depends(admin_user)) -> dict:
    """Where the KB's originals come from: a document source (a pushed file
    with a `source_ref` is then kept only until indexed, and fetched by it
    when needed again), or null to keep every pushed file. Versions pushed
    before, and pushes without a reference, keep their files. Logged."""
    try:
        found = await asyncio.to_thread(kbs.set_document_source, kb, request.source)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not found:
        raise HTTPException(status_code=404, detail="no such KB")
    await asyncio.to_thread(events.record, "admin", "document_source_set", user_id=user.id, username=user.username,
                            kb=kb, subject=request.source or "-")
    return {"name": kb, "document_source": request.source}


def _hashes_by_kb() -> dict[str, set[str]]:
    rows = db.run(lambda con: con.execute(
        "SELECT kb, content_hash FROM document_version WHERE status != 'deleted'").fetchall())
    out: dict[str, set[str]] = {}
    for kb, h in rows:
        out.setdefault(kb, set()).add(h)
    return out


@router.get("/api/v1/admin/originals", dependencies=ADMIN)
async def admin_originals() -> dict:
    """The document sources configured (name, title, host, auth kind; never
    a credential), the KBs that use each, and the originals cache: files,
    bytes, oldest and newest use (Unix time), its limits, files per KB."""
    listed = await asyncio.to_thread(kbs.list_kbs)
    sources = [s | {"kbs": [k["name"] for k in listed if k["document_source"] == s["name"]]}
               for s in originals.describe()]
    return {"sources": sources, "cache": await asyncio.to_thread(originals.summary, await asyncio.to_thread(
        _hashes_by_kb))}


@router.delete("/api/v1/admin/originals/cache")
async def admin_clear_originals(user: auth.User = Depends(admin_user)) -> dict:
    """Empty the originals cache: every original not kept is fetched from its
    document source again when next needed. Logged."""
    removed = await asyncio.to_thread(originals.clear)
    await asyncio.to_thread(events.record, "admin", "originals_cleared", user_id=user.id, username=user.username,
                            detail=removed)
    return removed


class TokenRequest(BaseModel):
    label: str = Field(min_length=1, max_length=100)
    # Every KB, present and future; or the KBs listed.
    all_kbs: bool = False
    kbs: list[str] = []
    scopes: list[str] = Field(min_length=1)


@router.get("/api/v1/admin/token-scopes", dependencies=ADMIN)
async def admin_token_scopes() -> list[dict]:
    """The endpoint scopes a token can hold; `available` false for planned endpoints."""
    return [{"scope": k, "available": v} for k, v in tokens.SCOPES.items()]


@router.get("/api/v1/admin/tokens", dependencies=ADMIN)
async def admin_tokens() -> list[dict]:
    """Every API token, without its secret."""
    return await asyncio.to_thread(tokens.list_tokens)


@router.post("/api/v1/admin/tokens", status_code=201)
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


@router.delete("/api/v1/admin/tokens/{token_id}", dependencies=ADMIN, status_code=204)
async def admin_delete_token(token_id: str) -> None:
    if not await asyncio.to_thread(tokens.delete, token_id):
        raise HTTPException(status_code=404, detail="no such token")


@router.get("/api/v1/admin/users", dependencies=ADMIN)
async def admin_users() -> list[dict]:
    """Every account with its groups (LDAP users' as of their last login)."""
    return await asyncio.to_thread(auth.list_users)


class LocalUserRequest(BaseModel):
    username: str
    password: str
    display_name: str = ""
    groups: list[str] = []
    is_admin: bool = False


@router.post("/api/v1/admin/users", dependencies=ADMIN, status_code=201)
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


@router.put("/api/v1/admin/users/{user_id}/groups", dependencies=ADMIN)
async def admin_user_groups(user_id: str, request: GroupsRequest) -> dict:
    """Replace a local account's groups; LDAP users' groups come from the directory."""
    if not await asyncio.to_thread(auth.set_local_groups, user_id, request.groups):
        raise HTTPException(status_code=404, detail="no such local account")
    return {"id": user_id, "groups": sorted({g.casefold() for g in request.groups})}


class PasswordRequest(BaseModel):
    password: str


@router.put("/api/v1/admin/users/{user_id}/password")
async def admin_set_password(user_id: str, request: PasswordRequest, user: auth.User = Depends(admin_user)) -> dict:
    """Reset a local account's password; its sessions end. Directory
    accounts' passwords are the directory's (404). Logged."""
    try:
        username = await asyncio.to_thread(auth.set_local_password, user_id, request.password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if username is None:
        raise HTTPException(status_code=404, detail="no such local account")
    await asyncio.to_thread(events.record, "admin", "password_set", user_id=user.id, username=user.username,
                            subject=username)
    return {"id": user_id}


class UserStatusRequest(BaseModel):
    disabled: bool


@router.patch("/api/v1/admin/users/{user_id}", dependencies=ADMIN)
async def admin_user_status(user_id: str, request: UserStatusRequest) -> dict:
    """Disable an account (its sessions end at once) or enable it again."""
    if not await asyncio.to_thread(auth.set_disabled, user_id, request.disabled):
        raise HTTPException(status_code=404, detail="no such account")
    return {"id": user_id, "disabled": request.disabled}


class DebugSetting(BaseModel):
    on: bool


@router.get("/api/v1/admin/llm-debug", dependencies=ADMIN)
async def admin_llm_debug() -> DebugSetting:
    """Whether answer records keep the raw LLM exchange (lancy.debug)."""
    return DebugSetting(on=await asyncio.to_thread(debug.enabled))


@router.put("/api/v1/admin/llm-debug", dependencies=ADMIN)
async def admin_set_llm_debug(request: DebugSetting) -> DebugSetting:
    await asyncio.to_thread(debug.set_enabled, request.on)
    return request


class RetrievalOut(BaseModel):
    current: retrieval_settings.Retrieval
    defaults: retrieval_settings.Retrieval  # the deployment's
    saved: bool  # an admin's settings replace the defaults


async def _retrieval() -> RetrievalOut:
    saved = await asyncio.to_thread(retrieval_settings.saved)
    return RetrievalOut(current=await asyncio.to_thread(retrieval_settings.current),
                        defaults=retrieval_settings.defaults(), saved=bool(saved))


@router.get("/api/v1/admin/retrieval", dependencies=ADMIN)
async def admin_retrieval() -> RetrievalOut:
    """The retrieval settings in force, and the deployment's defaults."""
    return await _retrieval()


@router.put("/api/v1/admin/retrieval", dependencies=ADMIN)
async def admin_set_retrieval(request: retrieval_settings.Retrieval) -> RetrievalOut:
    """Replace the retrieval settings; from the next question on."""
    await asyncio.to_thread(retrieval_settings.save, request)
    return await _retrieval()


@router.delete("/api/v1/admin/retrieval", dependencies=ADMIN)
async def admin_reset_retrieval() -> RetrievalOut:
    """Back to the deployment's settings."""
    await asyncio.to_thread(retrieval_settings.save, None)
    return await _retrieval()


class LlmOut(BaseModel):
    current: llm_settings.LLM
    defaults: llm_settings.LLM  # the deployment's
    saved: bool  # an admin's settings replace the defaults
    api_key_set: bool  # LLM_API_KEY in the environment; sent with every request


async def _llm() -> LlmOut:
    saved = await asyncio.to_thread(llm_settings.saved)
    return LlmOut(current=llm_settings.current(), defaults=llm_settings.defaults(), saved=bool(saved),
                  api_key_set=settings().llm_api_key is not None)


@router.get("/api/v1/admin/llm", dependencies=ADMIN)
async def admin_llm() -> LlmOut:
    """The LLM in use, and the deployment's."""
    return await _llm()


@router.post("/api/v1/admin/llm/check", dependencies=ADMIN)
async def admin_check_llm(request: llm_settings.LLM) -> list[dict]:
    """The endpoint tried with these settings, unsaved, step by step ({step,
    ok, detail}; ok null for a step not run): endpoint, model, tool call,
    JSON output."""
    return await llm_settings.check(request)


@router.put("/api/v1/admin/llm", dependencies=ADMIN)
async def admin_set_llm(request: llm_settings.LLM) -> LlmOut:
    """Use this LLM from the next question on. Refused (422) unless the
    check passes, so a mistyped endpoint does not stop every answer."""
    steps = await llm_settings.check(request)
    if failed := next((st for st in steps if st["ok"] is False), None):
        raise HTTPException(status_code=422, detail=f"check failed at {failed['step']}: {failed['detail']}")
    await asyncio.to_thread(llm_settings.save, request)
    clients.llm = answer.generator()
    logger.info("LLM changed to %s at %s", request.model, request.base_url)
    return await _llm()


@router.delete("/api/v1/admin/llm", dependencies=ADMIN)
async def admin_reset_llm() -> LlmOut:
    """Back to the deployment's LLM."""
    await asyncio.to_thread(llm_settings.save, None)
    clients.llm = answer.generator()
    logger.info("LLM back to the deployment's")
    return await _llm()


class RetentionOut(BaseModel):
    policy: retention.Policy
    due: dict[str, int]            # what applying the policy now would remove
    last_run: dict | None          # {at, by, counts}


@router.get("/api/v1/admin/retention", dependencies=ADMIN)
async def admin_retention() -> RetentionOut:
    """The retention policy (lancy.retention), what it would remove now, its last run."""
    p = await asyncio.to_thread(retention.policy)
    return RetentionOut(policy=p, due=await asyncio.to_thread(retention.due, p),
                        last_run=await asyncio.to_thread(retention.last_run))


@router.post("/api/v1/admin/retention/due", dependencies=ADMIN)
async def admin_retention_due(request: retention.Policy) -> dict[str, int]:
    """What a policy would remove now, before it is saved."""
    return await asyncio.to_thread(retention.due, request)


@router.put("/api/v1/admin/retention", dependencies=ADMIN)
async def admin_set_retention(request: retention.Policy) -> RetentionOut:
    await asyncio.to_thread(retention.set_policy, request)
    return await admin_retention()


@router.post("/api/v1/admin/retention/apply")
async def admin_apply_retention(user: auth.User = Depends(admin_user)) -> RetentionOut:
    """Apply the saved policy now."""
    p = await asyncio.to_thread(retention.policy)
    await asyncio.to_thread(retention.apply, p, user.id, user.username)
    return await admin_retention()


@router.get("/api/v1/admin/jobs", dependencies=ADMIN)
async def admin_jobs(
    finished: Literal["done", "failed", "cancelled"] | None = None, limit: int = Query(50, ge=1, le=500),
) -> dict:
    """The intake queue: whether the ingest is stopped (`stopped`: by whom and
    when, or null), the worker's last contact (with the server's time
    to compare), queued jobs by kind, the running jobs, the next `limit`
    queued in the order the worker takes them, the last day's outcomes with
    the median run and wait time, and the last `limit` finished jobs
    (`finished`: of that state only). Each job carries its version's file
    name and title. A job is cancelled at POST /api/v1/jobs/{id}/cancel."""
    return await asyncio.to_thread(intake.queue_overview, limit, finished)


class IngestRequest(BaseModel):
    stopped: bool


@router.put("/api/v1/admin/ingest")
async def admin_ingest(request: IngestRequest, user: auth.User = Depends(admin_user)) -> dict:
    """Stop the ingest across all KBs, or start it again. Stopped, pushes are
    still accepted and queued, but no job starts; the running one goes back
    to its place in the queue within seconds, unless its chunks are being
    written already, which finishes it. It holds until started again, also
    through restarts. Logged."""
    if await asyncio.to_thread(intake.set_stopped, request.stopped, user.username):
        await asyncio.to_thread(events.record, "admin", "ingest_stopped" if request.stopped else "ingest_started",
                                user_id=user.id, username=user.username)
    return {"stopped": await asyncio.to_thread(intake.stopped)}


@router.post("/api/v1/admin/ingest/run-now")
async def admin_ingest_run_now(user: auth.User = Depends(admin_user)) -> dict:
    """Drain queued document intake jobs immediately outside the night window."""
    if await asyncio.to_thread(intake.stopped) is not None:
        raise HTTPException(status_code=409, detail="worker is stopped; start it first")
    req = await asyncio.to_thread(entity_queue.request_intake_run_now, user.username)
    await asyncio.to_thread(
        events.record, "admin", "ingest_run_now", user_id=user.id, username=user.username
    )
    return {"run_now": True, "requested": req}


@router.get("/api/v1/admin/entity-queue", dependencies=ADMIN)
async def admin_entity_queue(
    finished: Literal["done", "failed", "cancelled"] | None = None, limit: int = Query(30, ge=1, le=500),
) -> dict:
    """The Entity & Timeline Queue (ADR 0005): night window status, pause
    state, queued linking/summarization jobs, running jobs and recent outcomes."""
    return await asyncio.to_thread(entity_queue.overview, limit, finished)


class EntityQueuePauseRequest(BaseModel):
    paused: bool


@router.put("/api/v1/admin/entity-queue/paused")
async def admin_entity_queue_pause(request: EntityQueuePauseRequest, user: auth.User = Depends(admin_user)) -> dict:
    """Pause or resume the Entity & Timeline Queue."""
    state = await asyncio.to_thread(entity_queue.set_paused, request.paused, user.username)
    await asyncio.to_thread(
        events.record,
        "admin",
        "entity_queue_paused" if request.paused else "entity_queue_resumed",
        user_id=user.id,
        username=user.username,
    )
    return {"paused": state}


@router.post("/api/v1/admin/entity-queue/run-now")
async def admin_entity_queue_run_now(user: auth.User = Depends(admin_user)) -> dict:
    """Drain queued entity & timeline jobs immediately outside the night window."""
    if await asyncio.to_thread(entity_queue.paused) is not None:
        raise HTTPException(status_code=409, detail="entity queue is paused; resume it first")
    req = await asyncio.to_thread(entity_queue.request_run_now, user.username)
    await asyncio.to_thread(
        events.record, "admin", "entity_queue_run_now", user_id=user.id, username=user.username
    )
    return {"run_now": True, "requested": req}


@router.post("/api/v1/admin/entity-queue/retry-failed")
async def admin_entity_queue_retry_failed(user: auth.User = Depends(admin_user)) -> dict:
    """Re-queue all failed entity & timeline jobs."""
    requeued = await asyncio.to_thread(entity_queue.retry_failed)
    await asyncio.to_thread(
        events.record,
        "admin",
        "entity_queue_retry_failed",
        user_id=user.id,
        username=user.username,
        detail={"requeued": requeued},
    )
    return {"requeued": requeued}


@router.post("/api/v1/admin/entity-queue/jobs/{job_id}/cancel")
async def admin_cancel_entity_job(job_id: str, user: auth.User = Depends(admin_user)) -> dict:
    """Cancel a queued entity job."""
    job = await asyncio.to_thread(entity_queue.cancel_job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="no entity job with this ID")
    return job


@router.get("/api/v1/admin/night-window", dependencies=ADMIN)
async def admin_night_window() -> dict:
    """Current night-window configuration and whether it is active now."""
    cfg = await asyncio.to_thread(entity_queue.night_window)
    return {
        **cfg.model_dump(),
        "active_now": entity_queue.in_window(cfg),
        "next_start": entity_queue.next_window_start(cfg),
    }


@router.put("/api/v1/admin/night-window")
async def admin_set_night_window(request: entity_queue.NightWindow, user: auth.User = Depends(admin_user)) -> dict:
    """Update the night window for entity & timeline background work."""
    cfg = await asyncio.to_thread(entity_queue.set_night_window, request)
    await asyncio.to_thread(
        events.record,
        "admin",
        "night_window_updated",
        user_id=user.id,
        username=user.username,
        detail=cfg.model_dump(),
    )
    return {
        **cfg.model_dump(),
        "active_now": entity_queue.in_window(cfg),
        "next_start": entity_queue.next_window_start(cfg),
    }


@router.post("/api/v1/admin/kbs/{kb}/entities/summarize")
async def admin_queue_kb_summaries(kb: str, user: auth.User = Depends(admin_user)) -> dict:
    """Queue overnight LLM event extraction and entity brief refreshes for all
    linked documents and entities in `kb`."""
    if not await asyncio.to_thread(kbs.exists, kb):
        raise HTTPException(status_code=404, detail="no such KB")
    counts = await asyncio.to_thread(entity_summary.queue_kb_summaries, kb)
    await asyncio.to_thread(
        events.record, "admin", "entity_summaries_queued", user_id=user.id, username=user.username, kb=kb, detail=counts
    )
    return {"kb": kb, **counts}


class EntitySettings(BaseModel):
    # Invoices, credit notes and every event's value, for readers and the LLM.
    sales_figures: bool


@router.get("/api/v1/admin/entity-settings", dependencies=ADMIN)
async def admin_entity_settings() -> EntitySettings:
    """What readers get to see of master data objects and their ERP events."""
    return EntitySettings(sales_figures=await asyncio.to_thread(entities.sales_figures))


@router.put("/api/v1/admin/entity-settings")
async def admin_set_entity_settings(request: EntitySettings, user: auth.User = Depends(admin_user)) -> EntitySettings:
    """Show or leave out sales figures, from the next request on."""
    await asyncio.to_thread(entities.set_sales_figures, request.sales_figures)
    await asyncio.to_thread(events.record, "admin", "entity_settings_updated", user_id=user.id, username=user.username,
                            detail=request.model_dump())
    return request


@router.get("/api/v1/admin/entities/overview", dependencies=ADMIN)
async def admin_entities_overview(
    kb: str | None = None,
    type: str | None = None,
    q: str = "",
    include_inactive: bool = False,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> dict:
    """Admin summary of registered entity types, per-KB brief coverage, and
    a filterable list of master-data objects."""
    if kb and not await asyncio.to_thread(kbs.exists, kb):
        raise HTTPException(status_code=404, detail="no such KB")
    return await asyncio.to_thread(entities.admin_overview, kb, type, q, include_inactive, limit, offset)


class EntityActiveBody(BaseModel):
    active: bool


@router.patch("/api/v1/admin/entities/{type}/{key}")
async def admin_set_entity_active(
    type: str, key: str, body: EntityActiveBody, user: auth.User = Depends(admin_user)
) -> dict:
    """Activate or soft-deactivate one master-data entity without altering its fields."""
    try:
        ent = await asyncio.to_thread(entities.set_entity_active, type, key, body.active)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if ent is None:
        raise HTTPException(status_code=404, detail=f"unknown {type} '{key}'")
    await entity_linker.sync_entities_to_index(clients.os_client, [ent])
    await asyncio.to_thread(
        events.record,
        "admin",
        "entity_activated" if body.active else "entity_deactivated",
        user_id=user.id,
        username=user.username,
        detail={"type": type, "key": key},
    )
    return ent


@router.delete("/api/v1/admin/entities/{type}/{key}")
async def admin_purge_entity(type: str, key: str, user: auth.User = Depends(admin_user)) -> dict:
    """Permanently delete one master-data entity, its links, briefs, orphaned events,
    and OpenSearch chunk tags."""
    try:
        res = await asyncio.to_thread(entities.purge_entity, type, key)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if res is None:
        raise HTTPException(status_code=404, detail=f"unknown {type} '{key}'")
    chunks_updated = await entity_linker.remove_entities_from_index(
        clients.os_client, [entity_linker.entity_ref(res["type"], res["key"])]
    )
    out = {**res, "chunks_updated": chunks_updated}
    await asyncio.to_thread(
        events.record, "admin", "entity_purged", user_id=user.id, username=user.username, detail=out
    )
    return out


@router.delete("/api/v1/admin/entity-types/{type}")
async def admin_purge_entity_type(type: str, user: auth.User = Depends(admin_user)) -> dict:
    """Permanently delete an entity type and all entities under it."""
    try:
        res = await asyncio.to_thread(entities.purge_entity_type, type)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if res is None:
        raise HTTPException(status_code=404, detail=f"unknown entity type '{type}'")
    chunks_updated = await entity_linker.remove_entities_from_index(clients.os_client, res["tags"])
    out = {k: v for k, v in res.items() if k != "tags"} | {"chunks_updated": chunks_updated}
    await asyncio.to_thread(
        events.record, "admin", "entity_type_purged", user_id=user.id, username=user.username, detail=out
    )
    return out


@router.get("/api/v1/admin/stats", dependencies=ADMIN)
async def admin_stats(days: int = Query(30, ge=1, le=365)) -> dict:
    """Usage over the last `days` days (answers, logins, ingestion; lancy.usage),
    the app database's size, per KB its documents and chunks in the index, and
    the server's version and start time."""
    result = await asyncio.to_thread(usage.usage, days)
    result["index"] = await stats.index_overview(clients.os_client, settings().index)
    result["server"] = {"version": version("lancy"), "started_at": _STARTED_AT.isoformat()}
    return result


@router.get("/api/v1/admin/events", dependencies=ADMIN)
async def admin_events(
    kind: events.Kind | None = None, outcome: str | None = None, kb: str | None = None,
    days: int | None = Query(None, ge=1), limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
) -> dict:
    """The event log, newest first: logins and ingestion results (lancy.events),
    filtered by kind, outcome, KB and the last so many days."""
    return await asyncio.to_thread(events.query, kind, outcome, kb, days, limit, offset)
