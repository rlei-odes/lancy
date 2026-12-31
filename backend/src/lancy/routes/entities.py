"""Master-data entity push and reconciliation API (lancy.entities, ADR 0005)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from lancy import auth, clients, entities, entity_linker, entity_queue, kbs
from lancy.deps import caller, intake_caller, intake_kb, readable_kb

router = APIRouter()


class EntityTypeBody(BaseModel):
    label: str
    description: str
    key_pattern: str | None = None
    context_words: list[str] = []
    metadata_fields: list[str] = []


class AliasIn(BaseModel):
    alias: str
    kind: str | None = None
    match_mode: entities.MatchMode | None = None


class RelationIn(BaseModel):
    rel: str
    target_type: str
    target_key: str
    attributes: dict[str, Any] = {}


class EntityUpsertBody(BaseModel):
    label: str | None = None
    status: str | None = None
    match_mode: entities.MatchMode | None = None
    aliases: list[AliasIn | str] = []
    attributes: dict[str, Any] = {}
    relations: list[RelationIn] | None = None
    active: bool = True


class EntityBulkItem(EntityUpsertBody):
    key: str


class EntityBulkBody(BaseModel):
    mode: Literal["upsert", "snapshot"] = "upsert"
    max_drop_percent: int = Field(default=20, ge=0, le=100)
    items: list[EntityBulkItem]


class EventEntityRef(BaseModel):
    type: str
    key: str


class EventRefIn(BaseModel):
    ref: str
    ref_type: str | None = None
    match_mode: entities.MatchMode | None = None


class ErpEventIn(BaseModel):
    external_id: str
    event_date: str | None = None
    category: str | None = None
    summary: str
    # Units ordered, produced, delivered or returned, and what they are worth.
    quantity: float | None = Field(default=None, allow_inf_nan=False)
    unit: str | None = None
    value: float | None = Field(default=None, allow_inf_nan=False)
    currency: str | None = None  # ISO 4217, with `value`
    status: str | None = None
    kb: str | None = None
    attributes: dict[str, Any] = {}
    entities: list[EventEntityRef]
    references: list[EventRefIn | str] = []


class ErpEventBulkBody(BaseModel):
    items: list[ErpEventIn]


class ExplicitDocumentsBody(BaseModel):
    doc_ids: list[str]


def _since(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        t = datetime.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="since: not an ISO 8601 time") from exc
    return (t if t.tzinfo else t.replace(tzinfo=UTC)).astimezone(UTC).isoformat(timespec="milliseconds")


def _dump_aliases(items: list[AliasIn | str]) -> list[dict | str]:
    return [a.model_dump() if isinstance(a, AliasIn) else a for a in items]


def _dump_relations(items: list[RelationIn] | None) -> list[dict] | None:
    return [r.model_dump() for r in items] if items is not None else None


@router.put("/api/v1/entity-types/{type}")
async def put_entity_type(
    type: str,
    body: EntityTypeBody,
    _user: auth.User = Depends(intake_caller("entities:write")),
) -> dict:
    """Register or update a master data type (e.g. project, customer)."""
    try:
        return await asyncio.to_thread(
            entities.upsert_type,
            type,
            body.label,
            body.description,
            body.key_pattern,
            body.context_words,
            body.metadata_fields,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/api/v1/entity-types")
async def get_entity_types(
    _user: auth.User = Depends(caller("entities:read")),
) -> list[dict]:
    """List registered master data types."""
    return await asyncio.to_thread(entities.list_types)


@router.put("/api/v1/entities/{type}/{key}")
async def put_entity(
    type: str,
    key: str,
    body: EntityUpsertBody,
    response: Response,
    _user: auth.User = Depends(intake_caller("entities:write")),
) -> dict:
    """Idempotently create or update one master data object with its aliases
    and outgoing relations."""
    try:
        result = await asyncio.to_thread(
            entities.upsert_entity,
            type,
            key,
            body.label,
            body.status,
            body.match_mode,
            _dump_aliases(body.aliases),
            body.attributes,
            _dump_relations(body.relations),
            body.active,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if result["created"]:
        response.status_code = 201
    await entity_linker.sync_entities_to_index(clients.os_client, [result["entity"]])
    if not result["unchanged"] and result["entity"]["active"]:
        ent = result["entity"]
        await asyncio.to_thread(entity_queue.enqueue_entity_link, ent["id"], ent["type"], ent["key"], ent["label"])
    return result


@router.post("/api/v1/entities/{type}/bulk")
async def bulk_entities(
    type: str,
    body: EntityBulkBody,
    _user: auth.User = Depends(intake_caller("entities:write")),
) -> dict:
    """Upsert a batch of master data objects, or apply a full snapshot that
    soft-deactivates missing keys (guarded by `max_drop_percent`)."""
    raw_items = [
        {
            "key": item.key,
            "label": item.label,
            "status": item.status,
            "match_mode": item.match_mode,
            "aliases": _dump_aliases(item.aliases),
            "attributes": item.attributes,
            "relations": _dump_relations(item.relations),
            "active": item.active,
        }
        for item in body.items
    ]
    try:
        result = await asyncio.to_thread(
            entities.bulk_upsert_entities, type, raw_items, body.mode, body.max_drop_percent
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except entities.SnapshotDropError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await entity_linker.sync_type_to_index(clients.os_client, type)
    if result["created"] + result["updated"] > 0:
        pushed_keys = {item["key"] for item in raw_items if item["active"]}
        rows, _ = await asyncio.to_thread(entities.list_entities, type, True)
        for ent in rows:
            if ent["key"] in pushed_keys:
                await asyncio.to_thread(
                    entity_queue.enqueue_entity_link, ent["id"], ent["type"], ent["key"], ent["label"]
                )
    return result


@router.delete("/api/v1/entities/{type}/{key}")
async def delete_entity(
    type: str,
    key: str,
    _user: auth.User = Depends(intake_caller("entities:write")),
) -> dict:
    """Soft-deactivate a master data object (historical links are preserved)."""
    try:
        deactivated = await asyncio.to_thread(entities.deactivate_entity, type, key)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not deactivated:
        raise HTTPException(status_code=404, detail=f"unknown {type} '{key}'")
    if ent := await asyncio.to_thread(entities.get_entity, type, key):
        await entity_linker.sync_entities_to_index(clients.os_client, [ent])
    return {"deactivated": True, "type": type, "key": key}


@router.get("/api/v1/entities/{type}")
async def list_entities(
    type: str,
    response: Response,
    active: bool | None = Query(None, description="true: active only; false: inactive only"),
    since: str | None = Query(None, description="ISO 8601: only entities updated after it"),
    sort: Literal["key", "updated"] = Query("key"),
    limit: int | None = Query(None, ge=1, le=1000),
    cursor: str | None = Query(None, description="X-Next-Cursor of the previous page"),
    _user: auth.User = Depends(intake_caller("entities:read")),
) -> list[dict]:
    """List master data objects of one type for reconciliation (cursor-paged)."""
    try:
        rows, next_cursor = await asyncio.to_thread(
            entities.list_entities, type, active, _since(since), sort, limit, cursor
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if next_cursor:
        response.headers["X-Next-Cursor"] = next_cursor
    return rows


@router.get("/api/v1/entities/{type}/{key}")
async def get_entity(
    type: str,
    key: str,
    _user: auth.User = Depends(caller("entities:read")),
) -> dict:
    """One master data object with its aliases and relations."""
    found = await asyncio.to_thread(entities.get_entity, type, key)
    if found is None:
        raise HTTPException(status_code=404, detail=f"unknown {type} '{key}'")
    return found


@router.get("/api/v1/entities/{type}/{key}/related")
async def get_related_entities(
    type: str,
    key: str,
    target_type: str | None = None,
    max_hops: int = Query(1, ge=1, le=3),
    limit: int = Query(50, ge=1, le=200),
    _user: auth.User = Depends(caller("entities:read")),
) -> dict:
    """Entities connected to this one through `entity_edge`, up to 3 hops."""
    try:
        return await asyncio.to_thread(entities.related_entities, type, key, target_type, max_hops, limit)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/api/v1/entity-events/bulk")
async def bulk_erp_events(
    body: ErpEventBulkBody,
    user: auth.User = Depends(intake_caller("entities:write")),
) -> dict:
    """Idempotently push ERP timeline events (sales orders, deliveries, batches)
    linked to one or more master data objects, with optional transaction
    references for automatic document bridging."""
    raw_items = []
    for item in body.items:
        if item.kb is not None:
            await intake_kb(user, item.kb)
            if not await asyncio.to_thread(kbs.exists, item.kb):
                raise HTTPException(status_code=404, detail=f"no such KB '{item.kb}'")
        raw_items.append({
            "external_id": item.external_id,
            "event_date": item.event_date,
            "category": item.category,
            "summary": item.summary,
            "quantity": item.quantity,
            "unit": item.unit,
            "value": item.value,
            "currency": item.currency,
            "status": item.status,
            "kb": item.kb,
            "attributes": item.attributes,
            "entities": [e.model_dump() for e in item.entities],
            "references": [r.model_dump() if isinstance(r, EventRefIn) else r for r in item.references],
        })
    try:
        result = await asyncio.to_thread(entities.bulk_upsert_erp_events, raw_items)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if result["created"] + result["updated"] > 0:
        ref_targets = {
            (e["type"], e["key"])
            for item in raw_items
            if item["references"]
            for e in item["entities"]
        }
        for etype, ekey in sorted(ref_targets):
            if ent := await asyncio.to_thread(entities.get_entity, etype, ekey):
                if ent["active"]:
                    await asyncio.to_thread(
                        entity_queue.enqueue_entity_link, ent["id"], ent["type"], ent["key"], ent["label"]
                    )
        # Queue overnight brief refreshes for KBs where touched entities have context.
        all_targets = {(e["type"], e["key"], item["kb"]) for item in raw_items for e in item["entities"]}
        for etype, ekey, item_kb in sorted(all_targets, key=lambda x: (x[0], x[1], x[2] or "")):
            if ent := await asyncio.to_thread(entities.get_entity, etype, ekey):
                if not ent["active"]:
                    continue
                target_kbs = (
                    [item_kb]
                    if item_kb
                    else await asyncio.to_thread(
                        lambda eid=ent["id"]: [
                            r[0]
                            for r in entities.db.run(
                                lambda con: con.execute(
                                    "SELECT DISTINCT kb FROM entity_document WHERE entity_id = ?", (eid,)
                                ).fetchall()
                            )
                        ]
                    )
                )
                for target_kb in target_kbs:
                    await asyncio.to_thread(
                        entity_queue.enqueue,
                        "summarize_entity",
                        {"entity_id": ent["id"], "type": ent["type"], "key": ent["key"], "label": ent["label"]},
                        target_kb,
                    )
    return result


@router.delete("/api/v1/entity-events/{external_id}")
async def delete_erp_event(
    external_id: str,
    _user: auth.User = Depends(intake_caller("entities:write")),
) -> dict:
    """Delete a pushed ERP event and its references."""
    try:
        deleted = await asyncio.to_thread(entities.delete_erp_event, external_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail=f"unknown ERP event '{external_id}'")
    return {"deleted": True, "external_id": external_id}


@router.get("/api/v1/entity-events")
async def get_entity_events(
    entity_type: str | None = None,
    entity_key: str | None = None,
    origin: Literal["erp", "document"] | None = None,
    kb: str | None = None,
    limit: int = Query(100, ge=1, le=500),
    user: auth.User = Depends(caller("entities:read")),
) -> list[dict]:
    """List timeline events, optionally narrowed to one entity, origin or KB."""
    if kb is not None:
        await readable_kb(kb, user)
        allowed_kbs = None
    else:
        allowed_kbs = [item["name"] for item in await asyncio.to_thread(kbs.readable, user)]
    try:
        return await asyncio.to_thread(entities.list_events, entity_type, entity_key, origin, kb, allowed_kbs, limit)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.put("/api/v1/kbs/{kb}/entities/{type}/{key}/documents")
async def put_explicit_documents(
    kb: str,
    type: str,
    key: str,
    body: ExplicitDocumentsBody,
    user: auth.User = Depends(intake_caller("entities:write")),
) -> dict:
    """Push explicit `(entity -> doc_id)` subject links for a KB when an
    external system already knows which documents belong to an entity."""
    await intake_kb(user, kb)
    if not await asyncio.to_thread(kbs.exists, kb):
        raise HTTPException(status_code=404, detail="no such KB")
    try:
        result = await asyncio.to_thread(entities.set_explicit_documents, kb, type, key, body.doc_ids)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if clients.os_client is not None:
        affected = [d["doc"] for d in result["documents"]] + result["removed_docs"]
        for doc in dict.fromkeys(affected):
            await entity_linker.link_document(clients.os_client, kb, doc)
    return result


@router.get("/api/v1/kbs/{kb}/entities/suggest")
async def suggest_entities(
    kb: str,
    q: str = Query("", description="Prefix or substring matching key, alias or label"),
    type: str | None = Query(None, description="Restrict suggestions to one entity type"),
    limit: int = Query(12, ge=1, le=50),
    user: auth.User = Depends(caller("entities:read")),
) -> list[dict]:
    """Autocomplete suggestions for `@` mentions in chat and search."""
    await readable_kb(kb, user)
    try:
        return await asyncio.to_thread(entities.suggest, kb, q, type, limit)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/api/v1/kbs/{kb}/entities/{type}/{key}/timeline")
async def get_entity_timeline(
    kb: str,
    type: str,
    key: str,
    include_mentions: bool = Query(True, description="Include documents that only mention the entity"),
    limit: int = Query(200, ge=1, le=500),
    from_year: int | None = Query(None, ge=1, le=9998, description="Events and documents from this year on"),
    to_year: int | None = Query(None, ge=1, le=9998, description="Up to and with this year; leaves out undated ones"),
    user: auth.User = Depends(caller("entities:read")),
) -> dict:
    """Chronological Entity Timeline within one KB: master data header,
    aliases, relations, precomputed brief, ERP + document events, linked
    documents, and the counts and sales of every year (`years`)."""
    await readable_kb(kb, user)
    try:
        return await asyncio.to_thread(entities.timeline, kb, type, key, include_mentions, limit, from_year, to_year)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/api/v1/kbs/{kb}/entities/{type}/{key}/documents")
async def get_entity_documents(
    kb: str,
    type: str,
    key: str,
    user: auth.User = Depends(caller("entities:read")),
) -> list[dict]:
    """Documents linked to an entity within one KB."""
    await readable_kb(kb, user)
    try:
        return await asyncio.to_thread(entities.list_entity_documents, kb, type, key)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
