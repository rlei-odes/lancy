"""Deterministic entity linking and OpenSearch chunk tagging (ADR 0005).

Maps documents and individual chunks to pushed master data objects (and
transitively through pushed ERP event references such as sales orders and
batches), writing:

1. `entity_document` and `entity_chunk` in Turso (preserving `source='api'`
   explicit links), and
2. `entities_subject` and `entities_mention` keyword arrays on the chunks in
   OpenSearch via bulk partial document updates (no re-embedding).

Also keeps the small `<index>-entities` OpenSearch lookup index in sync for
fast prefix/fuzzy `@` mention autocomplete and entity lookup.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal

from opensearchpy import AsyncOpenSearch, NotFoundError

from lancy import db, entities, search
from lancy.config import settings

logger = logging.getLogger("lancy.entity_linker")

# Fallback context words when an entity_type defines none of its own.
# Intentionally omits ultra-generic tokens like "nr"/"no" so "DIN Nr. 47119"
# does not false-match a bare short alias.
DEFAULT_CONTEXT_WORDS: tuple[str, ...] = (
    "projekt",
    "project",
    "art",
    "artikel",
    "part",
    "teil",
    "auftrag",
    "order",
    "kunde",
    "customer",
    "batch",
    "charge",
    "los",
    "ref",
)

# Single-token code scanner: keeps '-', '_', '.', '/' inside compound tokens so
# hyphenated traps like "CH-47119" or "SUP-88412" stay whole and never match a
# bare numeric alias "47119" or "88412".
_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9]+(?:[-_./][A-Za-z0-9]+)*(?![A-Za-z0-9])")
_ISO_DATE_RE = re.compile(r"(?<!\d)(20\d{2}-\d{2}-\d{2})(?!\d)")
_CONTEXT_WINDOW_CHARS = 45
_MAX_CHUNKS_PER_DOC = 10_000


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def entity_ref(type_: str, key: str) -> str:
    """Canonical tag stored in OpenSearch `entities_subject` / `entities_mention`."""
    return f"{type_}:{key}"


@dataclass(frozen=True)
class ChunkInput:
    chunk_id: str
    chunk_index: int
    content: str
    part: str = ""


@dataclass(frozen=True)
class DocumentLink:
    entity_id: int
    type: str
    key: str
    role: Literal["subject", "mention"]
    source: str
    confidence: float
    match_count: int
    match_share: float | None
    doc_date: str | None


@dataclass(frozen=True)
class ChunkLink:
    chunk_id: str
    entity_id: int
    type: str
    key: str
    role: Literal["subject", "mention"]
    source: str
    confidence: float
    chunk_date: str | None


@dataclass
class LinkResult:
    documents: list[DocumentLink]
    chunks: list[ChunkLink]
    # chunk_id -> (entities_subject, entities_mention)
    chunk_tags: dict[str, tuple[list[str], list[str]]]


@dataclass(frozen=True)
class _TypeSpec:
    type: str
    key_pattern: re.Pattern[str] | None
    context_re: re.Pattern[str]
    metadata_fields: tuple[str, ...]


@dataclass(frozen=True)
class _EntitySpec:
    id: int
    type: str
    key: str


@dataclass(frozen=True)
class _Candidate:
    entity_id: int
    type: str
    match_mode: str
    is_event_ref: bool = False


@dataclass
class _Hit:
    entity_id: int
    match_mode: str
    is_event_ref: bool
    has_context: bool


def _compile_context_re(words: list[str]) -> re.Pattern[str]:
    terms = [w.strip().rstrip(".") for w in words if w.strip()] or list(DEFAULT_CONTEXT_WORDS)
    escaped = [re.escape(w) for w in sorted(set(terms), key=len, reverse=True)]
    return re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(escaped) + r")\.?(?![A-Za-z0-9])", re.IGNORECASE)


def _extract_metadata_values(metadata: dict[str, Any], field_path: str) -> list[str]:
    """Read scalar or list string values from fixed metadata or dotted `extra.*` paths."""
    if not metadata:
        return []
    if field_path.startswith("extra."):
        parts = field_path.split(".")[1:]
        # Accept both split `{extra: {...}}` (OpenSearch chunk) and raw pushed metadata dicts.
        root = metadata.get("extra") if isinstance(metadata.get("extra"), dict) else metadata
        cur: Any = root
        for part in parts:
            cur = cur.get(part) if isinstance(cur, dict) else None
        items = cur if isinstance(cur, list) else [cur]
    else:
        val = metadata.get(field_path)
        items = val if isinstance(val, list) else [val]
    return [str(v).strip() for v in items if v is not None and not isinstance(v, (dict, list)) and str(v).strip()]


def _resolve_doc_date(metadata: dict[str, Any], title: str, filename: str) -> str | None:
    for field_name in ("document_released_at", "document_created_at"):
        raw = metadata.get(field_name)
        if isinstance(raw, str) and len(raw) >= 10:
            try:
                return date.fromisoformat(raw[:10]).isoformat()
            except ValueError:
                pass
    for text in (filename, title):
        if m := _ISO_DATE_RE.search(text or ""):
            try:
                return date.fromisoformat(m.group(1)).isoformat()
            except ValueError:
                pass
    return None


@dataclass
class Catalog:
    """In-memory snapshot of active entities, aliases and ERP event references
    for fast deterministic matching."""

    types: dict[str, _TypeSpec]
    entities_by_id: dict[int, _EntitySpec]
    # (entity_type, norm) -> unique entity_ids (all match modes, for Layer 1 metadata)
    meta_lookup: dict[tuple[str, str], list[int]]
    # norm -> candidates for Layer 1 metadata event references
    meta_ref_lookup: dict[str, list[int]]
    # norm -> single-token candidates (match_mode in ('any', 'metadata_or_context'))
    code_lookup: dict[str, list[_Candidate]]
    # Multi-word phrases (containing whitespace): (compiled_regex, {lower_phrase: [Candidate]})
    phrase_groups: list[tuple[re.Pattern[str], dict[str, list[_Candidate]]]] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.entities_by_id

    @classmethod
    def load(cls) -> Catalog:
        """Load active entity types, entities, aliases and ERP event references from Turso. Blocking."""

        def tx(con):
            type_rows = con.execute(
                "SELECT type, key_pattern, context_words, metadata_fields FROM entity_type"
            ).fetchall()
            entity_rows = con.execute(
                "SELECT id, type, key, key_norm, match_mode FROM entity WHERE active = 1"
            ).fetchall()
            alias_rows = con.execute(
                """SELECT a.entity_id, e.type, a.alias, a.alias_norm, a.match_mode
                   FROM entity_alias a JOIN entity e ON e.id = a.entity_id
                   WHERE e.active = 1"""
            ).fetchall()
            ref_rows = con.execute(
                """SELECT r.ref, r.ref_norm, r.match_mode, e.id, e.type
                   FROM entity_event_ref r
                   JOIN entity_event_entity ee ON ee.event_id = r.event_id
                   JOIN entity e ON e.id = ee.entity_id
                   WHERE e.active = 1"""
            ).fetchall()
            return type_rows, entity_rows, alias_rows, ref_rows

        type_rows, entity_rows, alias_rows, ref_rows = db.run(tx)

        types: dict[str, _TypeSpec] = {}
        for t, pat, ctx_json, meta_json in type_rows:
            compiled = re.compile(pat) if pat else None
            types[t] = _TypeSpec(
                type=t,
                key_pattern=compiled,
                context_re=_compile_context_re(json.loads(ctx_json)),
                metadata_fields=tuple(json.loads(meta_json)),
            )

        entities_by_id: dict[int, _EntitySpec] = {}
        meta_sets: dict[tuple[str, str], set[int]] = defaultdict(set)
        meta_ref_sets: dict[str, set[int]] = defaultdict(set)
        code_map: dict[str, list[_Candidate]] = defaultdict(list)
        phrase_map: dict[str, list[_Candidate]] = defaultdict(list)

        def register_text(raw_text: str, normalized: str, cand: _Candidate) -> None:
            if cand.match_mode == "metadata_only" or not normalized:
                return
            if any(ch.isspace() for ch in raw_text.strip()):
                phrase_map[raw_text.strip().casefold()].append(cand)
            else:
                code_map[normalized].append(cand)

        for eid, etype, key, key_norm, mode in entity_rows:
            entities_by_id[eid] = _EntitySpec(id=eid, type=etype, key=key)
            meta_sets[(etype, key_norm)].add(eid)
            register_text(key, key_norm, _Candidate(eid, etype, mode, is_event_ref=False))

        for eid, etype, alias, alias_norm, mode in alias_rows:
            meta_sets[(etype, alias_norm)].add(eid)
            register_text(alias, alias_norm, _Candidate(eid, etype, mode, is_event_ref=False))

        for ref, ref_norm, mode, eid, etype in ref_rows:
            meta_ref_sets[ref_norm].add(eid)
            register_text(ref, ref_norm, _Candidate(eid, etype, mode, is_event_ref=True))

        # Deduplicate candidate lists per token.
        code_lookup = {k: list(dict.fromkeys(v)) for k, v in code_map.items()}
        phrase_groups: list[tuple[re.Pattern[str], dict[str, list[_Candidate]]]] = []
        if phrase_map:
            sorted_phrases = sorted(phrase_map.keys(), key=len, reverse=True)
            for i in range(0, len(sorted_phrases), 200):
                batch = sorted_phrases[i : i + 200]
                pat = re.compile(
                    r"(?<![A-Za-z0-9])(?:" + "|".join(re.escape(p) for p in batch) + r")(?![A-Za-z0-9])",
                    re.IGNORECASE,
                )
                phrase_groups.append((pat, {p: list(dict.fromkeys(phrase_map[p])) for p in batch}))

        return cls(
            types=types,
            entities_by_id=entities_by_id,
            meta_lookup={k: sorted(v) for k, v in meta_sets.items()},
            meta_ref_lookup={k: sorted(v) for k, v in meta_ref_sets.items()},
            code_lookup=code_lookup,
            phrase_groups=phrase_groups,
        )

    def _has_context(self, text: str, start: int, etype: str) -> bool:
        window = text[max(0, start - _CONTEXT_WINDOW_CHARS) : start]
        spec = self.types.get(etype)
        rx = spec.context_re if spec else _compile_context_re([])
        return rx.search(window) is not None

    def _scan_text(self, text: str) -> list[_Hit]:
        """Find all candidate hits in `text`, recording whether a context word
        preceded each match (for `metadata_or_context` gating)."""
        if not text:
            return []
        hits: list[_Hit] = []
        seen_spans: set[tuple[int, int, int]] = set()

        def emit(cand: _Candidate, start: int, end: int) -> None:
            sig = (start, end, cand.entity_id)
            if sig in seen_spans:
                return
            seen_spans.add(sig)
            has_ctx = cand.match_mode == "any" or self._has_context(text, start, cand.type)
            hits.append(_Hit(cand.entity_id, cand.match_mode, cand.is_event_ref, has_ctx))

        # 1. Single-token code lookup (O(text length)).
        for m in _TOKEN_RE.finditer(text):
            token = m.group(0)
            n = entities.norm(token)
            matched_whole = False
            if cands := self.code_lookup.get(n):
                matched_whole = True
                for cand in cands:
                    emit(cand, m.start(), m.end())
            # For underscore-delimited compounds (e.g. filenames like
            # "FAI_M47119_RevA" or "Spec_123456_A_003_Rev1"), check contiguous
            # 1..3 underscore-separated windows while keeping hyphens intact
            # so "CH-47119" never splits.
            if not matched_whole and "_" in token:
                parts = token.split("_")
                offsets: list[tuple[int, int]] = []
                pos = m.start()
                for part in parts:
                    offsets.append((pos, pos + len(part)))
                    pos += len(part) + 1
                # Prefer longest matching windows first so "123456_A_003" wins over "123456".
                covered: set[int] = set()
                for span_len in (3, 2, 1):
                    for idx in range(len(parts) - span_len + 1):
                        if any(j in covered for j in range(idx, idx + span_len)):
                            continue
                        sub = "_".join(parts[idx : idx + span_len])
                        sub_norm = entities.norm(sub)
                        if sub_cands := self.code_lookup.get(sub_norm):
                            seg_start = offsets[idx][0]
                            seg_end = offsets[idx + span_len - 1][1]
                            for cand in sub_cands:
                                emit(cand, seg_start, seg_end)
                            covered.update(range(idx, idx + span_len))

        # 2. Custom entity_type.key_pattern (catches space-separated variants like "M 47119").
        for spec in self.types.values():
            if spec.key_pattern is None:
                continue
            for m in spec.key_pattern.finditer(text):
                n = entities.norm(m.group(0))
                for cand in self.code_lookup.get(n, ()):
                    if cand.type == spec.type:
                        emit(cand, m.start(), m.end())

        # 3. Multi-word phrases (e.g. customer names or space-separated aliases).
        for pat, group_map in self.phrase_groups:
            for m in pat.finditer(text):
                for cand in group_map.get(m.group(0).casefold(), ()):
                    emit(cand, m.start(), m.end())

        return hits

    def match_document(
        self,
        kb: str,
        doc: str,
        doc_id: str | None,
        title: str,
        filename: str,
        metadata: dict[str, Any],
        chunks: list[ChunkInput],
        explicit_entity_ids: set[int] | None = None,
    ) -> LinkResult:
        """Pure deterministic matching for one document and its chunks."""
        doc_date = _resolve_doc_date(metadata, title, filename)
        explicit_ids = {eid for eid in (explicit_entity_ids or set()) if eid in self.entities_by_id}

        # Layer 1: DMS metadata fields.
        meta_ids: set[int] = set()
        for spec in self.types.values():
            for field_path in spec.metadata_fields:
                for val in _extract_metadata_values(metadata, field_path):
                    n = entities.norm(val)
                    for eid in self.meta_lookup.get((spec.type, n), ()):
                        meta_ids.add(eid)
                    for eid in self.meta_ref_lookup.get(n, ()):
                        meta_ids.add(eid)

        # Layer 2a: Filename stem & DMS title.
        stem = Path(filename).stem if filename else ""
        title_raw_hits = self._scan_text(title) + self._scan_text(stem)

        # Layer 2b: Chunks.
        chunk_raw_hits: dict[str, list[_Hit]] = {}
        for c in chunks:
            chunk_raw_hits[c.chunk_id] = self._scan_text(c.content)

        # Co-occurrence promotion: if an entity already matched via explicit link,
        # metadata, or an `any`-mode hit anywhere in the doc, bare
        # `metadata_or_context` occurrences of the same entity in this doc count too.
        strong_ids: set[int] = set(explicit_ids) | set(meta_ids)
        for h in title_raw_hits:
            if h.match_mode == "any":
                strong_ids.add(h.entity_id)
        for hits in chunk_raw_hits.values():
            for h in hits:
                if h.match_mode == "any":
                    strong_ids.add(h.entity_id)

        def accepted(h: _Hit) -> bool:
            return h.has_context or h.entity_id in strong_ids

        title_direct: set[int] = set()
        title_event_ref: set[int] = set()
        for h in title_raw_hits:
            if not accepted(h):
                continue
            if h.is_event_ref:
                title_event_ref.add(h.entity_id)
            else:
                title_direct.add(h.entity_id)

        min_chunk_idx = min((c.chunk_index for c in chunks), default=0)
        chunk_index_by_id = {c.chunk_id: c.chunk_index for c in chunks}

        match_count: dict[int, int] = defaultdict(int)
        matched_chunks: dict[int, set[str]] = defaultdict(set)
        in_first_chunk: set[int] = set()
        has_any_hit: set[int] = set()
        has_direct_hit: set[int] = set()
        has_event_ref_hit: set[int] = set()
        chunk_hits_by_chunk: dict[str, dict[int, tuple[str, bool]]] = defaultdict(dict)

        for cid, hits in chunk_raw_hits.items():
            for h in hits:
                if not accepted(h):
                    continue
                eid = h.entity_id
                match_count[eid] += 1
                matched_chunks[eid].add(cid)
                if chunk_index_by_id[cid] == min_chunk_idx:
                    in_first_chunk.add(eid)
                if h.match_mode == "any":
                    has_any_hit.add(eid)
                if h.is_event_ref:
                    has_event_ref_hit.add(eid)
                else:
                    has_direct_hit.add(eid)
                prev = chunk_hits_by_chunk[cid].get(eid)
                src = "event_ref" if h.is_event_ref else "text"
                if prev is None or (prev[0] == "event_ref" and src == "text"):
                    chunk_hits_by_chunk[cid][eid] = (src, h.match_mode == "any" or (prev[1] if prev else False))

        all_matched_ids = (
            explicit_ids | meta_ids | title_direct | title_event_ref | set(match_count.keys())
        )
        if not all_matched_ids:
            return LinkResult(
                documents=[],
                chunks=[],
                chunk_tags={c.chunk_id: ([], []) for c in chunks},
            )

        # Same-type occurrence totals for body-only share calculation.
        type_totals: dict[str, int] = defaultdict(int)
        for eid, cnt in match_count.items():
            type_totals[self.entities_by_id[eid].type] += cnt

        doc_links: list[DocumentLink] = []
        role_by_id: dict[int, Literal["subject", "mention"]] = {}
        source_by_id: dict[int, str] = {}
        conf_by_id: dict[int, float] = {}

        for eid in sorted(all_matched_ids):
            ent = self.entities_by_id[eid]
            cnt = match_count.get(eid, 0)
            total_same = type_totals.get(ent.type, 0)
            share = round(cnt / total_same, 4) if cnt > 0 and total_same > 0 else None

            if eid in explicit_ids:
                role: Literal["subject", "mention"] = "subject"
                source = "api"
                conf = 1.0
            elif eid in meta_ids:
                role, source, conf = "subject", "metadata", 1.0
            elif eid in title_direct:
                role, source, conf = "subject", "title", 0.95
            elif eid in title_event_ref:
                role, source, conf = "subject", "event_ref", 0.85
            elif eid in has_event_ref_hit and eid not in has_direct_hit:
                source = "event_ref"
                if eid in in_first_chunk or (share is not None and share >= 0.60):
                    role, conf = "subject", 0.85
                else:
                    role, conf = "mention", 0.80
            else:
                source = "text"
                penalty = 0.0 if eid in has_any_hit else 0.10
                if eid in in_first_chunk or (cnt >= 2 and share is not None and share >= 0.60):
                    role = "subject"
                    conf = round(max(0.50, min(0.90, 0.70 + 0.20 * (share or 0.0) - penalty)), 2)
                else:
                    role = "mention"
                    conf = round(max(0.35, min(0.70, 0.45 + 0.20 * min(cnt, 5) / 5 - penalty)), 2)

            role_by_id[eid] = role
            source_by_id[eid] = source
            conf_by_id[eid] = conf
            doc_links.append(
                DocumentLink(
                    entity_id=eid,
                    type=ent.type,
                    key=ent.key,
                    role=role,
                    source=source,
                    confidence=conf,
                    match_count=cnt,
                    match_share=share,
                    doc_date=doc_date,
                )
            )

        # Build chunk-level links (explicitly matched chunks for both subjects
        # and mentions; mentions only tag their matched chunks in OpenSearch,
        # while subjects tag all chunks of the document in OpenSearch).
        chunk_links: list[ChunkLink] = []
        for cid, emap in chunk_hits_by_chunk.items():
            for eid, (hit_src, _) in emap.items():
                ent = self.entities_by_id[eid]
                chunk_links.append(
                    ChunkLink(
                        chunk_id=cid,
                        entity_id=eid,
                        type=ent.type,
                        key=ent.key,
                        role=role_by_id[eid],
                        source=hit_src if source_by_id[eid] in ("text", "event_ref") else source_by_id[eid],
                        confidence=conf_by_id[eid],
                        chunk_date=doc_date,
                    )
                )

        subject_tags = sorted(entity_ref(d.type, d.key) for d in doc_links if d.role == "subject")
        chunk_tags: dict[str, tuple[list[str], list[str]]] = {}
        for c in chunks:
            mention_tags = sorted(
                entity_ref(self.entities_by_id[eid].type, self.entities_by_id[eid].key)
                for eid in chunk_hits_by_chunk.get(c.chunk_id, {})
                if role_by_id.get(eid) == "mention"
            )
            chunk_tags[c.chunk_id] = (list(subject_tags), mention_tags)

        return LinkResult(documents=doc_links, chunks=chunk_links, chunk_tags=chunk_tags)


# ── OpenSearch & Turso integration ───────────────────────────────────────────


def _entity_index_doc(ent: dict[str, Any]) -> dict[str, Any]:
    aliases = [a["alias"] for a in ent.get("aliases") or []]
    return {
        "entity_id": ent["id"],
        "type": ent["type"],
        "key": ent["key"],
        "key_norm": entities.norm(ent["key"]),
        "aliases": aliases,
        "aliases_norm": [entities.norm(a) for a in aliases],
        "label": ent.get("label") or "",
        "status": ent.get("status"),
        "active": bool(ent.get("active", True)),
        "attributes": ent.get("attributes") or {},
        "updated_at": ent.get("updated_at"),
    }


async def sync_entities_to_index(os_client: AsyncOpenSearch | None, items: list[dict[str, Any]]) -> int:
    """Upsert entity documents into `<index>-entities`. No-op when `os_client`
    is None (offline tests) or `items` is empty."""
    if os_client is None or not items:
        return 0
    await search.ensure_entities_index(os_client)
    index = search.entities_index()
    actions: list[dict[str, Any]] = []
    for ent in items:
        actions.append({"index": {"_index": index, "_id": entity_ref(ent["type"], ent["key"])}})
        actions.append(_entity_index_doc(ent))
    resp = await os_client.bulk(body=actions, params={"refresh": "true"})
    if resp.get("errors"):
        first = next((it for it in resp.get("items", []) if "error" in next(iter(it.values()))), None)
        raise RuntimeError(f"indexing entities failed: {first}")
    return len(items)


async def sync_type_to_index(os_client: AsyncOpenSearch | None, type_: str) -> int:
    """Sync all entities of `type_` from Turso into `<index>-entities`."""
    if os_client is None:
        return 0
    rows, _ = await asyncio.to_thread(entities.list_entities, type_)
    return await sync_entities_to_index(os_client, rows)


async def remove_entities_from_index(os_client: AsyncOpenSearch | None, tags: list[str]) -> int:
    """Remove deleted entity tags from `<index>-entities` and strip them from
    `entities_subject` / `entities_mention` on chunks in OpenSearch. No-op when
    `os_client` is None or `tags` is empty."""
    if os_client is None or not tags:
        return 0
    ent_index = search.entities_index()
    try:
        actions = [{"delete": {"_index": ent_index, "_id": tag}} for tag in tags]
        await os_client.bulk(body=actions, params={"refresh": "true"}, request_timeout=_OS_TIMEOUT_S)
    except NotFoundError:
        pass

    try:
        resp = await os_client.update_by_query(
            index=settings().index,
            body={
                "query": {
                    "bool": {
                        "should": [
                            {"terms": {"entities_subject": tags}},
                            {"terms": {"entities_mention": tags}},
                        ],
                        "minimum_should_match": 1,
                    }
                },
                "script": {
                    "lang": "painless",
                    "source": (
                        "if (ctx._source.entities_subject != null) "
                        "{ ctx._source.entities_subject.removeAll(params.tags); } "
                        "if (ctx._source.entities_mention != null) "
                        "{ ctx._source.entities_mention.removeAll(params.tags); }"
                    ),
                    "params": {"tags": tags},
                },
            },
            params={"refresh": "true", "conflicts": "proceed"},
            request_timeout=_OS_TIMEOUT_S,
        )
        return int(resp.get("updated", 0))
    except NotFoundError:
        return 0


_OS_TIMEOUT_S = 60


async def _bulk_tag_chunks(
    os_client: AsyncOpenSearch,
    chunk_tags: dict[str, tuple[list[str], list[str]]],
    refresh: bool = True,
) -> int:
    if not chunk_tags:
        return 0
    index = settings().index
    actions: list[dict[str, Any]] = []
    for cid, (subj, ment) in chunk_tags.items():
        actions.append({"update": {"_index": index, "_id": cid}})
        actions.append({"doc": {"entities_subject": subj, "entities_mention": ment}})
    params = {"refresh": "true"} if refresh else None
    resp = await os_client.bulk(body=actions, params=params, request_timeout=_OS_TIMEOUT_S)
    if resp.get("errors"):
        first = next((it for it in resp.get("items", []) if "error" in next(iter(it.values()))), None)
        raise RuntimeError(f"tagging chunks with entities failed: {first}")
    return len(chunk_tags)


def _persist_links(kb: str, doc: str, doc_id: str | None, result: LinkResult) -> None:
    now = _now()

    def tx(con):
        # Preserve source='api' explicit rows; replace derived document links.
        con.execute("DELETE FROM entity_document WHERE kb = ? AND doc = ? AND source != 'api'", (kb, doc))
        for d in result.documents:
            if d.source == "api":
                con.execute(
                    "UPDATE entity_document SET doc_date = COALESCE(?, doc_date), match_count = ?, match_share = ?,"
                    " updated_at = ? WHERE kb = ? AND doc = ? AND entity_id = ?",
                    (d.doc_date, d.match_count, d.match_share, now, kb, doc, d.entity_id),
                )
            else:
                con.execute(
                    """INSERT INTO entity_document
                         (kb, doc, doc_id, entity_id, role, source, confidence, match_count, match_share, doc_date, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT (kb, doc, entity_id) DO UPDATE SET
                         doc_id = excluded.doc_id,
                         role = excluded.role,
                         source = excluded.source,
                         confidence = excluded.confidence,
                         match_count = excluded.match_count,
                         match_share = excluded.match_share,
                         doc_date = excluded.doc_date,
                         updated_at = excluded.updated_at""",
                    (
                        kb,
                        doc,
                        doc_id,
                        d.entity_id,
                        d.role,
                        d.source,
                        d.confidence,
                        d.match_count,
                        d.match_share,
                        d.doc_date,
                        now,
                    ),
                )
        con.execute("DELETE FROM entity_chunk WHERE kb = ? AND doc = ?", (kb, doc))
        for c in result.chunks:
            con.execute(
                """INSERT INTO entity_chunk (kb, doc, chunk_id, entity_id, role, source, confidence, chunk_date)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (kb, doc, c.chunk_id, c.entity_id, c.role, c.source, c.confidence, c.chunk_date),
            )

    db.run(tx)


async def link_document(
    os_client: AsyncOpenSearch | None, kb: str, doc: str, *, refresh: bool = True
) -> dict[str, int]:
    """Deterministically link one indexed document and its chunks to active
    master data objects and tag its chunks in OpenSearch.

    Skips OpenSearch bulk updates for chunks whose entity tags are already up
    to date, and returns immediately when no active entities exist.
    """
    if os_client is None:
        return {"documents": 0, "chunks_linked": 0, "chunks_tagged": 0}
    catalog = await asyncio.to_thread(Catalog.load)
    if catalog.empty:
        return {"documents": 0, "chunks_linked": 0, "chunks_tagged": 0}

    try:
        response = await os_client.search(
            index=settings().index,
            body={
                "size": _MAX_CHUNKS_PER_DOC,
                "_source": [
                    "content",
                    "doc_title",
                    "title",
                    "doc_id",
                    "chunk_index",
                    "part",
                    "document_released_at",
                    "document_created_at",
                    "extra",
                    "entities_subject",
                    "entities_mention",
                ],
                "query": {"bool": {"filter": [{"term": {"kb": kb}}, {"term": {"doc": doc}}]}},
                "sort": [{"part": "asc"}, {"chunk_index": "asc"}],
            },
            request_timeout=_OS_TIMEOUT_S,
        )
    except NotFoundError:
        return {"documents": 0, "chunks_linked": 0, "chunks_tagged": 0}

    hits = response["hits"]["hits"]
    if not hits:
        return {"documents": 0, "chunks_linked": 0, "chunks_tagged": 0}

    first_src = hits[0]["_source"]
    doc_id = first_src.get("doc_id")
    title = str(first_src.get("title") or first_src.get("doc_title") or "")
    filename = doc.rsplit("/", 1)[-1]
    metadata = {
        k: first_src.get(k)
        for k in ("title", "document_released_at", "document_created_at", "extra")
        if first_src.get(k) is not None
    }
    chunk_inputs = [
        ChunkInput(
            chunk_id=h["_id"],
            chunk_index=int(h["_source"].get("chunk_index") or 0),
            content=str(h["_source"].get("content") or ""),
            part=str(h["_source"].get("part") or ""),
        )
        for h in hits
    ]
    current_tags = {
        h["_id"]: (
            sorted(h["_source"].get("entities_subject") or []),
            sorted(h["_source"].get("entities_mention") or []),
        )
        for h in hits
        if "entities_subject" in h["_source"] or "entities_mention" in h["_source"]
    }

    explicit_ids = await asyncio.to_thread(
        lambda: {
            r[0]
            for r in db.run(
                lambda con: con.execute(
                    "SELECT entity_id FROM entity_document WHERE kb = ? AND doc = ? AND source = 'api'",
                    (kb, doc),
                ).fetchall()
            )
        }
    )

    result = catalog.match_document(kb, doc, doc_id, title, filename, metadata, chunk_inputs, explicit_ids)
    await asyncio.to_thread(_persist_links, kb, doc, doc_id, result)
    changed_tags = {
        cid: tags for cid, tags in result.chunk_tags.items() if current_tags.get(cid) != tags
    }
    tagged = await _bulk_tag_chunks(os_client, changed_tags, refresh=refresh)
    logger.info(
        "linked %s/%s: %d entities, %d chunk links, %d chunks tagged",
        kb,
        doc,
        len(result.documents),
        len(result.chunks),
        tagged,
    )
    return {"documents": len(result.documents), "chunks_linked": len(result.chunks), "chunks_tagged": tagged}


async def find_candidate_docs_for_entity(
    os_client: AsyncOpenSearch, entity_id: int, kb: str | None = None, max_docs: int = 10_000
) -> list[tuple[str, str]]:
    """Find `(kb, doc)` pairs in OpenSearch that mention an entity's key,
    aliases or linked ERP event references — used for retroactive linking when
    new master data arrives after documents were already indexed."""

    def load_terms():
        def tx(con):
            ent = con.execute("SELECT type, key, match_mode FROM entity WHERE id = ?", (entity_id,)).fetchone()
            if ent is None:
                return None, []
            etype, key, mode = ent
            terms: list[str] = []
            if mode != "metadata_only":
                terms.append(key)
            for alias, amode in con.execute(
                "SELECT alias, match_mode FROM entity_alias WHERE entity_id = ?", (entity_id,)
            ).fetchall():
                if amode != "metadata_only":
                    terms.append(alias)
            for ref, rmode in con.execute(
                """SELECT r.ref, r.match_mode
                   FROM entity_event_ref r
                   JOIN entity_event_entity ee ON ee.event_id = r.event_id
                   WHERE ee.entity_id = ?""",
                (entity_id,),
            ).fetchall():
                if rmode != "metadata_only":
                    terms.append(ref)
            meta_fields = json.loads(
                (con.execute("SELECT metadata_fields FROM entity_type WHERE type = ?", (etype,)).fetchone() or ("[]",))[0]
            )
            return (etype, key, meta_fields), sorted(set(t.strip() for t in terms if t.strip()))

        return db.run(tx)

    info, terms = await asyncio.to_thread(load_terms)
    if info is None:
        return []
    etype, key, meta_fields = info
    tag = entity_ref(etype, key)

    should: list[dict[str, Any]] = [
        {"term": {"entities_subject": tag}},
        {"term": {"entities_mention": tag}},
    ]
    for term in terms:
        should.append({"match_phrase": {"content": term}})
        should.append({"match_phrase": {"doc_title": term}})
        for mf in meta_fields:
            should.append({"term": {mf: term}})

    filters: list[dict[str, Any]] = []
    if kb is not None:
        filters.append({"term": {"kb": kb}})

    try:
        resp = await os_client.search(
            index=settings().index,
            body={
                "size": 0,
                "query": {"bool": {"filter": filters, "should": should, "minimum_should_match": 1}},
                "aggs": {
                    "kbs": {
                        "terms": {"field": "kb", "size": 500},
                        "aggs": {"docs": {"terms": {"field": "doc", "size": max_docs}}},
                    }
                },
            },
            request_timeout=_OS_TIMEOUT_S,
        )
    except NotFoundError:
        return []

    found: list[tuple[str, str]] = []
    for kb_bucket in resp["aggregations"]["kbs"]["buckets"]:
        for doc_bucket in kb_bucket["docs"]["buckets"]:
            found.append((kb_bucket["key"], doc_bucket["key"]))
    return found


def unlink_documents(kb: str, docs: list[str]) -> int:
    """Remove entity document/chunk links and document-origin events for deleted
    documents in Turso. Blocking."""
    if not docs:
        return 0

    def tx(con):
        removed = 0
        for doc in docs:
            removed += con.execute("DELETE FROM entity_document WHERE kb = ? AND doc = ?", (kb, doc)).rowcount
            con.execute("DELETE FROM entity_chunk WHERE kb = ? AND doc = ?", (kb, doc))
            ev_ids = [
                r[0]
                for r in con.execute(
                    "SELECT id FROM entity_event WHERE origin = 'document' AND kb = ? AND doc = ?", (kb, doc)
                ).fetchall()
            ]
            for eid in ev_ids:
                con.execute("DELETE FROM entity_event_entity WHERE event_id = ?", (eid,))
                con.execute("DELETE FROM entity_event_ref WHERE event_id = ?", (eid,))
                con.execute("DELETE FROM entity_event WHERE id = ?", (eid,))
        return removed

    return db.run(tx)


def unlink_kb(con, kb: str) -> None:
    """Remove all KB-scoped entity rows inside an existing Turso transaction (used by kbs.delete)."""
    ev_ids = [
        r[0]
        for r in con.execute("SELECT id FROM entity_event WHERE origin = 'document' AND kb = ?", (kb,)).fetchall()
    ]
    for eid in ev_ids:
        con.execute("DELETE FROM entity_event_entity WHERE event_id = ?", (eid,))
        con.execute("DELETE FROM entity_event_ref WHERE event_id = ?", (eid,))
        con.execute("DELETE FROM entity_event WHERE id = ?", (eid,))
    for table in ("entity_document", "entity_chunk", "entity_brief", "entity_job"):
        con.execute(f"DELETE FROM {table} WHERE kb = ?", (kb,))
