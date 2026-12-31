"""Master-data entity graph and ERP events stored in Turso
(docs/adr/0005-master-data-entity-graph.md).

Blocking Turso helpers, called through `asyncio.to_thread` from the API routes.
Turso does not enable foreign-key cascades by default, so deletes clean up
child tables explicitly inside the same transaction.
"""

from __future__ import annotations

import base64
import json
import math
import re
from datetime import UTC, date, datetime
from typing import Any, Literal

from lancy import db, intake

MatchMode = Literal["any", "metadata_or_context", "metadata_only"]
MATCH_MODES: frozenset[str] = frozenset({"any", "metadata_or_context", "metadata_only"})

_TYPE_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_REL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
_NORM_RE = re.compile(r"[^A-Za-z0-9]")
_DIGITS_ONLY_RE = re.compile(r"^[\d\s._/-]+$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_WORD_RE = re.compile(r"[^\s,;:!?()\"']+")

MAX_SEGMENT_LEN = 200
MAX_BULK_ITEMS = 5000
MAX_HOPS = 3
# The ERP event categories Lancy names and counts with; any other is kept and shown as pushed.
CATEGORIES = ("sales_order", "production_batch", "delivery", "rma", "complaint", "invoice", "credit_note")
# Those that exist for their amount only: hidden with the sales figures.
SALES_CATEGORIES = ("invoice", "credit_note")
_SALES_KEY = "entity_sales_figures"


class SnapshotDropError(Exception):
    """A full-snapshot push would deactivate more active entities than allowed."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _sales_figures(con) -> bool:
    row = con.execute("SELECT value FROM app_setting WHERE key = ?", (_SALES_KEY,)).fetchone()
    return bool(row and json.loads(row[0]))


def sales_figures() -> bool:
    """Whether readers, and the LLM, get sales figures; off unless an admin turns them on. Blocking."""
    return db.run(_sales_figures)


def set_sales_figures(shown: bool) -> None:
    """Blocking."""
    db.run(lambda con: con.execute(
        "INSERT INTO app_setting VALUES (?, ?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value,"
        " updated_at = excluded.updated_at", (_SALES_KEY, json.dumps(shown), _now())))


def _visible(con) -> str:
    """The condition on `entity_event ev` that leaves out invoices and credit notes while sales figures are off."""
    if _sales_figures(con):
        return "1 = 1"
    return f"coalesce(ev.category, '') NOT IN ({', '.join(repr(c) for c in SALES_CATEGORIES)})"


def _category(value: str | None) -> str | None:
    """A pushed category; the ones Lancy knows in any spelling ("Credit note") as their name."""
    text = str(value or "").strip()
    known = re.sub(r"[\s-]+", "_", text.lower())
    return known if known in CATEGORIES else text or None


def norm(text: str) -> str:
    """Comparison form for business identifiers: upper-case alphanumeric only.
    'M-47119' and 'm47119' become 'M47119'."""
    return _NORM_RE.sub("", text.strip().upper())


def infer_match_mode(value: str) -> MatchMode:
    """Default text-matching specificity for a key, alias or ERP reference.

    Distinctive codes (letter prefix or structured separators like M47119,
    123456_A_003, SO-2025-88412) match in any text. Bare short numbers (digits
    only, fewer than 7 digits, e.g. 47119) require DMS metadata or a context
    word nearby to avoid matching postal codes, quantities or DIN standards.
    Very short tokens (< 3 alnum chars) match metadata only.
    """
    cleaned = value.strip()
    n = norm(cleaned)
    if len(n) < 3:
        return "metadata_only"
    if _DIGITS_ONLY_RE.fullmatch(cleaned) and len(n) < 7:
        return "metadata_or_context"
    return "any"


def check_type(value: str) -> str:
    v = value.strip()
    if not _TYPE_RE.fullmatch(v):
        raise ValueError("entity type must start with a lower-case letter and use only a-z, 0-9, _ or - (max 64)")
    return v


def check_rel(value: str) -> str:
    v = value.strip()
    if not _REL_RE.fullmatch(v):
        raise ValueError("relation must start with a letter and use only A-Z, a-z, 0-9, _ or - (max 64)")
    return v


def check_segment(name: str, value: str) -> str:
    v = value.strip()
    if not v or v in (".", "..") or "/" in v or _CONTROL_RE.search(v) or len(v) > MAX_SEGMENT_LEN:
        raise ValueError(f"invalid {name}: must be 1..{MAX_SEGMENT_LEN} chars without '/', control chars, '.' or '..'")
    return v


def check_match_mode(value: str | None, fallback_text: str) -> MatchMode:
    if value is None:
        return infer_match_mode(fallback_text)
    if value not in MATCH_MODES:
        raise ValueError(f"match_mode must be one of {', '.join(sorted(MATCH_MODES))}")
    return value  # type: ignore[return-value]


def check_date(value: str | None) -> str | None:
    if value is None:
        return None
    v = value.strip()
    if not v:
        return None
    try:
        return date.fromisoformat(v[:10]).isoformat()
    except ValueError as exc:
        raise ValueError(f"invalid ISO date '{value}'; expected YYYY-MM-DD") from exc


def check_pattern(pattern: str | None) -> str | None:
    if pattern is None:
        return None
    v = pattern.strip()
    if not v:
        return None
    try:
        re.compile(v)
    except re.error as exc:
        raise ValueError(f"invalid key_pattern regex: {exc}") from exc
    return v


def _clean_str_list(values: list[str] | None, name: str) -> list[str]:
    if not values:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in values:
        if not isinstance(item, str) or not item.strip() or _CONTROL_RE.search(item):
            raise ValueError(f"{name} entries must be non-empty strings without control characters")
        cleaned = item.strip()
        if cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
    return out


# ── Entity types ─────────────────────────────────────────────────────────────


def _type_row(row) -> dict:
    return {
        "type": row[0],
        "label": row[1],
        "description": row[2],
        "key_pattern": row[3],
        "context_words": json.loads(row[4]),
        "metadata_fields": json.loads(row[5]),
        "updated_at": row[6],
    }


def upsert_type(
    type_: str,
    label: str,
    description: str,
    key_pattern: str | None = None,
    context_words: list[str] | None = None,
    metadata_fields: list[str] | None = None,
) -> dict:
    t = check_type(type_)
    lbl = label.strip()
    desc = description.strip()
    if not lbl:
        raise ValueError("label must not be empty")
    if not desc:
        raise ValueError("description must not be empty")
    pat = check_pattern(key_pattern)
    ctx = _clean_str_list(context_words, "context_words")
    meta_fields = _clean_str_list(metadata_fields, "metadata_fields")
    now = _now()

    def tx(con):
        con.execute(
            """INSERT INTO entity_type (type, label, description, key_pattern, context_words, metadata_fields, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (type) DO UPDATE SET
                 label = excluded.label,
                 description = excluded.description,
                 key_pattern = excluded.key_pattern,
                 context_words = excluded.context_words,
                 metadata_fields = excluded.metadata_fields,
                 updated_at = excluded.updated_at""",
            (t, lbl, desc, pat, _json(ctx), _json(meta_fields), now),
        )
        row = con.execute(
            "SELECT type, label, description, key_pattern, context_words, metadata_fields, updated_at"
            " FROM entity_type WHERE type = ?",
            (t,),
        ).fetchone()
        return _type_row(row)

    return db.run(tx)


def list_types() -> list[dict]:
    def tx(con):
        rows = con.execute(
            "SELECT type, label, description, key_pattern, context_words, metadata_fields, updated_at"
            " FROM entity_type ORDER BY type"
        ).fetchall()
        return [_type_row(r) for r in rows]

    return db.run(tx)


def get_type(type_: str) -> dict | None:
    def tx(con):
        row = con.execute(
            "SELECT type, label, description, key_pattern, context_words, metadata_fields, updated_at"
            " FROM entity_type WHERE type = ?",
            (type_,),
        ).fetchone()
        return _type_row(row) if row else None

    return db.run(tx)


# ── Master data entities, aliases & relations ────────────────────────────────


def _normalize_aliases(aliases: list[dict | str] | None) -> list[dict]:
    if not aliases:
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for raw in aliases:
        if isinstance(raw, str):
            text = raw.strip()
            kind = None
            mode = None
        else:
            text = str(raw.get("alias", "")).strip()
            kind = raw.get("kind")
            if kind is not None:
                kind = str(kind).strip() or None
            mode = raw.get("match_mode")
        if not text or _CONTROL_RE.search(text) or len(text) > MAX_SEGMENT_LEN:
            raise ValueError(f"invalid alias '{text}'")
        if text in seen:
            continue
        seen.add(text)
        out.append({
            "alias": text,
            "alias_norm": norm(text),
            "kind": kind,
            "match_mode": check_match_mode(mode, text),
        })
    out.sort(key=lambda a: a["alias"])
    return out


def _normalize_relations(relations: list[dict] | None) -> list[dict]:
    if not relations:
        return []
    out: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    for raw in relations:
        rel = check_rel(str(raw.get("rel", "")))
        t_type = check_type(str(raw.get("target_type", "")))
        t_key = check_segment("target_key", str(raw.get("target_key", "")))
        attrs = raw.get("attributes") or {}
        if not isinstance(attrs, dict):
            raise ValueError("relation attributes must be a JSON object")
        sig = (rel, t_type, t_key)
        if sig in seen:
            continue
        seen.add(sig)
        out.append({"rel": rel, "target_type": t_type, "target_key": t_key, "attributes": attrs})
    out.sort(key=lambda r: (r["rel"], r["target_type"], r["target_key"]))
    return out


def _load_entity_details(con, entity_ids: list[int]) -> tuple[dict[int, list[dict]], dict[int, list[dict]]]:
    if not entity_ids:
        return {}, {}
    marks = ",".join("?" for _ in entity_ids)
    aliases: dict[int, list[dict]] = {eid: [] for eid in entity_ids}
    for eid, alias, kind, mode, source in con.execute(
        f"SELECT entity_id, alias, kind, match_mode, source FROM entity_alias"
        f" WHERE entity_id IN ({marks}) ORDER BY alias",
        entity_ids,
    ).fetchall():
        aliases[eid].append({"alias": alias, "kind": kind, "match_mode": mode, "source": source})

    relations: dict[int, list[dict]] = {eid: [] for eid in entity_ids}
    for src_id, rel, _dst_id, attrs, source, t_type, t_key, t_label in con.execute(
        f"""SELECT e.src_id, e.rel, e.dst_id, e.attributes, e.source, n.type, n.key, n.label
            FROM entity_edge e JOIN entity n ON n.id = e.dst_id
            WHERE e.src_id IN ({marks}) ORDER BY e.rel, n.type, n.key""",
        entity_ids,
    ).fetchall():
        relations[src_id].append({
            "direction": "out",
            "rel": rel,
            "target_type": t_type,
            "target_key": t_key,
            "target_label": t_label,
            "attributes": json.loads(attrs),
            "source": source,
        })
    for _src_id, rel, dst_id, attrs, source, s_type, s_key, s_label in con.execute(
        f"""SELECT e.src_id, e.rel, e.dst_id, e.attributes, e.source, n.type, n.key, n.label
            FROM entity_edge e JOIN entity n ON n.id = e.src_id
            WHERE e.dst_id IN ({marks}) ORDER BY e.rel, n.type, n.key""",
        entity_ids,
    ).fetchall():
        relations[dst_id].append({
            "direction": "in",
            "rel": rel,
            "target_type": s_type,
            "target_key": s_key,
            "target_label": s_label,
            "attributes": json.loads(attrs),
            "source": source,
        })
    return aliases, relations


def _entity_dict(row, aliases: list[dict], relations: list[dict]) -> dict:
    return {
        "id": row[0],
        "type": row[1],
        "key": row[2],
        "match_mode": row[3],
        "label": row[4],
        "status": row[5],
        "attributes": json.loads(row[6]),
        "active": bool(row[7]),
        "updated_at": row[8],
        "aliases": aliases,
        "relations": relations,
    }


def _upsert_one_in_tx(
    con,
    type_: str,
    key: str,
    label: str | None,
    status: str | None,
    match_mode: MatchMode,
    aliases: list[dict],
    attributes: dict,
    active: bool,
    now: str,
) -> tuple[int, str]:
    """Upsert entity row + api aliases. Returns (entity_id, state) where state
    is 'created', 'updated', or 'unchanged' (before relations)."""
    k_norm = norm(key)
    attrs_json = _json(attributes)
    lbl = label.strip() if isinstance(label, str) and label.strip() else None
    st = status.strip() if isinstance(status, str) and status.strip() else None
    active_int = int(active)

    existing = con.execute(
        "SELECT id, key_norm, match_mode, label, status, attributes, active FROM entity WHERE type = ? AND key = ?",
        (type_, key),
    ).fetchone()

    if existing is None:
        con.execute(
            """INSERT INTO entity (type, key, key_norm, match_mode, label, status, attributes, active, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (type_, key, k_norm, match_mode, lbl, st, attrs_json, active_int, now),
        )
        eid = con.execute("SELECT id FROM entity WHERE type = ? AND key = ?", (type_, key)).fetchone()[0]
        for a in aliases:
            con.execute(
                "INSERT INTO entity_alias (entity_id, alias, alias_norm, kind, match_mode, source)"
                " VALUES (?, ?, ?, ?, ?, 'api')",
                (eid, a["alias"], a["alias_norm"], a["kind"], a["match_mode"]),
            )
        return eid, "created"

    eid = existing[0]
    existing_aliases = [
        {"alias": r[0], "alias_norm": r[1], "kind": r[2], "match_mode": r[3]}
        for r in con.execute(
            "SELECT alias, alias_norm, kind, match_mode FROM entity_alias"
            " WHERE entity_id = ? AND source = 'api' ORDER BY alias",
            (eid,),
        ).fetchall()
    ]
    same_fields = (
        existing[1] == k_norm
        and existing[2] == match_mode
        and existing[3] == lbl
        and existing[4] == st
        and existing[5] == attrs_json
        and existing[6] == active_int
    )
    same_aliases = existing_aliases == aliases
    if same_fields and same_aliases:
        return eid, "unchanged"

    if not same_fields:
        con.execute(
            """UPDATE entity SET key_norm = ?, match_mode = ?, label = ?, status = ?,
                 attributes = ?, active = ?, updated_at = ?
               WHERE id = ?""",
            (k_norm, match_mode, lbl, st, attrs_json, active_int, now, eid),
        )
    else:
        con.execute("UPDATE entity SET updated_at = ? WHERE id = ?", (now, eid))

    if not same_aliases:
        con.execute("DELETE FROM entity_alias WHERE entity_id = ? AND source = 'api'", (eid,))
        for a in aliases:
            con.execute(
                """INSERT INTO entity_alias (entity_id, alias, alias_norm, kind, match_mode, source)
                   VALUES (?, ?, ?, ?, ?, 'api')
                   ON CONFLICT (entity_id, alias) DO UPDATE SET
                     alias_norm = excluded.alias_norm,
                     kind = excluded.kind,
                     match_mode = excluded.match_mode,
                     source = 'api'""",
                (eid, a["alias"], a["alias_norm"], a["kind"], a["match_mode"]),
            )
    return eid, "updated"


def _sync_relations_in_tx(
    con, src_id: int, relations: list[dict] | None, now: str
) -> tuple[bool, list[dict]]:
    """Replace outgoing `source='api'` edges for `src_id` when `relations` is
    not None. Returns (changed, unresolved_relations)."""
    if relations is None:
        return False, []
    unresolved: list[dict] = []
    desired: list[tuple[str, int, str]] = []
    for r in relations:
        row = con.execute(
            "SELECT id FROM entity WHERE type = ? AND key = ?", (r["target_type"], r["target_key"])
        ).fetchone()
        if row is None:
            unresolved.append({"rel": r["rel"], "target_type": r["target_type"], "target_key": r["target_key"]})
            continue
        desired.append((r["rel"], row[0], _json(r["attributes"])))
    desired.sort()

    existing = sorted(
        (r[0], r[1], r[2])
        for r in con.execute(
            "SELECT rel, dst_id, attributes FROM entity_edge WHERE src_id = ? AND source = 'api'",
            (src_id,),
        ).fetchall()
    )
    if existing == desired:
        return False, unresolved

    con.execute("DELETE FROM entity_edge WHERE src_id = ? AND source = 'api'", (src_id,))
    for rel, dst_id, attrs_json in desired:
        con.execute(
            """INSERT INTO entity_edge (src_id, rel, dst_id, attributes, source, updated_at)
               VALUES (?, ?, ?, ?, 'api', ?)
               ON CONFLICT (src_id, rel, dst_id) DO UPDATE SET
                 attributes = excluded.attributes,
                 source = 'api',
                 updated_at = excluded.updated_at""",
            (src_id, rel, dst_id, attrs_json, now),
        )
    con.execute("UPDATE entity SET updated_at = ? WHERE id = ?", (now, src_id))
    return True, unresolved


def upsert_entity(
    type_: str,
    key: str,
    label: str | None = None,
    status: str | None = None,
    match_mode: str | None = None,
    aliases: list[dict | str] | None = None,
    attributes: dict | None = None,
    relations: list[dict] | None = None,
    active: bool = True,
) -> dict:
    t = check_type(type_)
    k = check_segment("key", key)
    mode = check_match_mode(match_mode, k)
    clean_aliases = _normalize_aliases(aliases)
    clean_attrs = attributes or {}
    if not isinstance(clean_attrs, dict):
        raise ValueError("attributes must be a JSON object")
    clean_rels = _normalize_relations(relations) if relations is not None else None
    now = _now()

    def tx(con):
        if con.execute("SELECT 1 FROM entity_type WHERE type = ?", (t,)).fetchone() is None:
            raise LookupError(f"unknown entity type '{t}'; register it via PUT /api/v1/entity-types/{t} first")
        eid, state = _upsert_one_in_tx(con, t, k, label, status, mode, clean_aliases, clean_attrs, active, now)
        rel_changed, unresolved = _sync_relations_in_tx(con, eid, clean_rels, now)
        if state == "unchanged" and rel_changed:
            state = "updated"
        row = con.execute(
            "SELECT id, type, key, match_mode, label, status, attributes, active, updated_at"
            " FROM entity WHERE id = ?",
            (eid,),
        ).fetchone()
        amap, rmap = _load_entity_details(con, [eid])
        return {
            "entity": _entity_dict(row, amap[eid], rmap[eid]),
            "created": state == "created",
            "unchanged": state == "unchanged",
            "unresolved_relations": unresolved,
        }

    return db.run(tx)


def bulk_upsert_entities(
    type_: str,
    items: list[dict],
    mode: Literal["upsert", "snapshot"] = "upsert",
    max_drop_percent: int = 20,
) -> dict:
    t = check_type(type_)
    if len(items) > MAX_BULK_ITEMS:
        raise ValueError(f"at most {MAX_BULK_ITEMS} items per bulk request")
    if mode not in ("upsert", "snapshot"):
        raise ValueError("mode must be 'upsert' or 'snapshot'")
    if not 0 <= max_drop_percent <= 100:
        raise ValueError("max_drop_percent must be between 0 and 100")

    prepared: list[dict] = []
    seen_keys: set[str] = set()
    for raw in items:
        k = check_segment("key", str(raw.get("key", "")))
        if k in seen_keys:
            raise ValueError(f"duplicate key in bulk request: '{k}'")
        seen_keys.add(k)
        attrs = raw.get("attributes") or {}
        if not isinstance(attrs, dict):
            raise ValueError(f"attributes for '{k}' must be a JSON object")
        prepared.append({
            "key": k,
            "label": raw.get("label"),
            "status": raw.get("status"),
            "match_mode": check_match_mode(raw.get("match_mode"), k),
            "aliases": _normalize_aliases(raw.get("aliases")),
            "attributes": attrs,
            "relations": _normalize_relations(raw["relations"]) if raw.get("relations") is not None else None,
            "active": bool(raw.get("active", True)),
        })

    now = _now()

    def tx(con):
        if con.execute("SELECT 1 FROM entity_type WHERE type = ?", (t,)).fetchone() is None:
            raise LookupError(f"unknown entity type '{t}'; register it via PUT /api/v1/entity-types/{t} first")

        if mode == "snapshot":
            old_active = con.execute(
                "SELECT count(*) FROM entity WHERE type = ? AND active = 1", (t,)
            ).fetchone()[0]
            new_active = sum(1 for item in prepared if item["active"])
            if old_active > 0 and new_active < old_active * (1 - max_drop_percent / 100):
                raise SnapshotDropError(
                    f"snapshot aborted for '{t}': {old_active} active before, {new_active} in snapshot "
                    f"(max drop {max_drop_percent}%)"
                )

        # Pass 1: upsert all entities + aliases so intra-batch relations resolve in Pass 2.
        states: dict[str, tuple[int, str]] = {}
        for item in prepared:
            eid, state = _upsert_one_in_tx(
                con,
                t,
                item["key"],
                item["label"],
                item["status"],
                item["match_mode"],
                item["aliases"],
                item["attributes"],
                item["active"],
                now,
            )
            states[item["key"]] = (eid, state)

        # Pass 2: resolve and write relations.
        unresolved: list[dict] = []
        created = updated = unchanged = 0
        for item in prepared:
            eid, state = states[item["key"]]
            rel_changed, missing = _sync_relations_in_tx(con, eid, item["relations"], now)
            if missing:
                for m in missing:
                    unresolved.append({"from_key": item["key"], **m})
            if state == "created":
                created += 1
            elif state == "updated" or rel_changed:
                updated += 1
            else:
                unchanged += 1

        deactivated = 0
        if mode == "snapshot":
            active_rows = con.execute(
                "SELECT id, key FROM entity WHERE type = ? AND active = 1", (t,)
            ).fetchall()
            gone_ids = [r[0] for r in active_rows if r[1] not in seen_keys]
            for gid in gone_ids:
                con.execute("UPDATE entity SET active = 0, updated_at = ? WHERE id = ?", (now, gid))
            deactivated = len(gone_ids)

        return {
            "type": t,
            "mode": mode,
            "created": created,
            "updated": updated,
            "unchanged": unchanged,
            "deactivated": deactivated,
            "unresolved_relations": unresolved,
        }

    return db.run(tx)


def deactivate_entity(type_: str, key: str) -> bool:
    t = check_type(type_)
    k = check_segment("key", key)
    now = _now()

    def tx(con):
        cur = con.execute(
            "UPDATE entity SET active = 0, updated_at = ? WHERE type = ? AND key = ?",
            (now, t, k),
        )
        return cur.rowcount > 0

    return db.run(tx)


def get_entity(type_: str, key: str) -> dict | None:
    def tx(con):
        row = con.execute(
            "SELECT id, type, key, match_mode, label, status, attributes, active, updated_at"
            " FROM entity WHERE type = ? AND key = ?",
            (type_, key),
        ).fetchone()
        if row is None:
            return None
        amap, rmap = _load_entity_details(con, [row[0]])
        return _entity_dict(row, amap[row[0]], rmap[row[0]])

    return db.run(tx)


def _encode_cursor(sort: str, values: list[str]) -> str:
    return base64.urlsafe_b64encode(json.dumps({"s": sort, "v": values}).encode()).decode()


def _decode_cursor(cursor: str, sort: str) -> list[str]:
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor.encode()).decode())
    except Exception as exc:
        raise ValueError("invalid cursor") from exc
    if not isinstance(data, dict) or data.get("s") != sort or not isinstance(data.get("v"), list):
        raise ValueError("cursor does not match sort")
    return [str(x) for x in data["v"]]


def list_entities(
    type_: str,
    active: bool | None = None,
    since: str | None = None,
    sort: Literal["key", "updated"] = "key",
    limit: int | None = None,
    cursor: str | None = None,
) -> tuple[list[dict], str | None]:
    t = check_type(type_)
    after = _decode_cursor(cursor, sort) if cursor else None

    def tx(con):
        if con.execute("SELECT 1 FROM entity_type WHERE type = ?", (t,)).fetchone() is None:
            raise LookupError(f"unknown entity type '{t}'")

        where = ["type = ?"]
        params: list[Any] = [t]
        if active is not None:
            where.append("active = ?")
            params.append(int(active))
        if since is not None:
            where.append("updated_at > ?")
            params.append(since)
        if after is not None:
            if sort == "key":
                if len(after) != 1:
                    raise ValueError("invalid cursor")
                where.append("key > ?")
                params.append(after[0])
            else:
                if len(after) != 2:
                    raise ValueError("invalid cursor")
                where.append("(updated_at > ? OR (updated_at = ? AND key > ?))")
                params.extend([after[0], after[0], after[1]])

        order = "key ASC" if sort == "key" else "updated_at ASC, key ASC"
        sql = (
            "SELECT id, type, key, match_mode, label, status, attributes, active, updated_at"
            f" FROM entity WHERE {' AND '.join(where)} ORDER BY {order}"
        )
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit + 1)

        rows = con.execute(sql, params).fetchall()
        next_cursor = None
        if limit is not None and len(rows) > limit:
            rows = rows[:limit]
            last = rows[-1]
            next_cursor = _encode_cursor(sort, [last[2]] if sort == "key" else [last[8], last[2]])

        ids = [r[0] for r in rows]
        amap, rmap = _load_entity_details(con, ids)
        return [_entity_dict(r, amap[r[0]], rmap[r[0]]) for r in rows], next_cursor

    return db.run(tx)


def related_entities(
    type_: str,
    key: str,
    target_type: str | None = None,
    max_hops: int = 1,
    limit: int = 50,
) -> dict:
    """Multi-hop walk over `entity_edge` using a recursive CTE (verified on pyturso)."""
    hops = max(1, min(max_hops, MAX_HOPS))
    cap = max(1, min(limit, 200))
    if target_type is not None:
        target_type = check_type(target_type)

    def tx(con):
        start = con.execute("SELECT id FROM entity WHERE type = ? AND key = ?", (type_, key)).fetchone()
        if start is None:
            raise LookupError(f"unknown {type_} '{key}'")
        start_id = start[0]
        rows = con.execute(
            """WITH RECURSIVE walk(id, depth, path, via) AS (
                 SELECT ?, 0, ',' || ? || ',', ''
                 UNION ALL
                 SELECT CASE WHEN e.src_id = w.id THEN e.dst_id ELSE e.src_id END,
                        w.depth + 1,
                        w.path || (CASE WHEN e.src_id = w.id THEN e.dst_id ELSE e.src_id END) || ',',
                        w.via || CASE WHEN e.src_id = w.id THEN ' -' || e.rel || '-> '
                                      ELSE ' <-' || e.rel || '- ' END || n.key
                 FROM walk w
                 JOIN entity_edge e ON e.src_id = w.id OR e.dst_id = w.id
                 JOIN entity n ON n.id = CASE WHEN e.src_id = w.id THEN e.dst_id ELSE e.src_id END
                 WHERE w.depth < ?
                   AND n.active = 1
                   AND instr(w.path, ',' || n.id || ',') = 0
               )
               SELECT n.type, n.key, n.label, n.status, min(w.depth) AS depth, min(w.via) AS via
               FROM walk w
               JOIN entity n ON n.id = w.id
               WHERE w.depth > 0 AND (? IS NULL OR n.type = ?)
               GROUP BY n.id, n.type, n.key, n.label, n.status
               ORDER BY depth, n.type, n.key
               LIMIT ?""",
            (start_id, start_id, hops, target_type, target_type, cap + 1),
        ).fetchall()
        truncated = len(rows) > cap
        return {
            "truncated": truncated,
            "entities": [
                {"type": r[0], "key": r[1], "label": r[2], "status": r[3], "depth": r[4], "via": r[5].strip()}
                for r in rows[:cap]
            ],
        }

    return db.run(tx)


# ── ERP events and reference bridging ────────────────────────────────────────


def _normalize_event_refs(refs: list[dict | str] | None) -> list[dict]:
    if not refs:
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for raw in refs:
        if isinstance(raw, str):
            text = raw.strip()
            ref_type = None
            mode = None
        else:
            text = str(raw.get("ref", "")).strip()
            ref_type = raw.get("ref_type")
            if ref_type is not None:
                ref_type = str(ref_type).strip() or None
            mode = raw.get("match_mode")
        if not text or _CONTROL_RE.search(text) or len(text) > MAX_SEGMENT_LEN:
            raise ValueError(f"invalid event reference '{text}'")
        if text in seen:
            continue
        seen.add(text)
        out.append({
            "ref": text,
            "ref_norm": norm(text),
            "ref_type": ref_type,
            "match_mode": check_match_mode(mode, text),
        })
    out.sort(key=lambda r: r["ref"])
    return out


def _event_amounts(ext_id: str, raw: dict, targets: list[tuple[str, str]]) -> dict[str, Any]:
    """An event's quantity with its unit and value with its currency, checked."""
    out: dict[str, Any] = {}
    for name in ("quantity", "value"):
        n = raw.get(name)
        if n is not None and (isinstance(n, bool) or not isinstance(n, int | float) or not math.isfinite(n)):
            raise ValueError(f"{name} for event '{ext_id}' must be a number")
        out[name] = float(n) if n is not None else None
    out["unit"] = str(raw.get("unit") or "").strip() or None
    out["currency"] = str(raw.get("currency") or "").strip().upper() or None
    if out["unit"] and out["quantity"] is None:
        raise ValueError(f"event '{ext_id}' has a unit but no quantity")
    if (out["value"] is None) != (out["currency"] is None):
        raise ValueError(f"value and currency for event '{ext_id}' go together")
    if out["currency"] and not _CURRENCY_RE.match(out["currency"]):
        raise ValueError(f"currency for event '{ext_id}' must be an ISO 4217 code such as CHF")
    # With two projects on one event, each would count the whole quantity as its own.
    types = [t for t, _ in targets]
    if (out["quantity"] is not None or out["value"] is not None) and len(types) != len(set(types)):
        raise ValueError(
            f"event '{ext_id}' has a quantity or value but several entities of one type; push one event per order line"
        )
    return out


def bulk_upsert_erp_events(items: list[dict]) -> dict:
    """Idempotent bulk upsert of ERP events (`origin='erp'`), keyed by
    `external_id`. Links each event to one or more master data objects and
    registers transaction references (sales order, batch) for deterministic
    bridging."""
    if len(items) > MAX_BULK_ITEMS:
        raise ValueError(f"at most {MAX_BULK_ITEMS} events per bulk request")

    prepared: list[dict] = []
    seen_ext: set[str] = set()
    for raw in items:
        ext_id = check_segment("external_id", str(raw.get("external_id", "")))
        if ext_id in seen_ext:
            raise ValueError(f"duplicate external_id in bulk request: '{ext_id}'")
        seen_ext.add(ext_id)
        summary = str(raw.get("summary", "")).strip()
        if not summary:
            raise ValueError(f"summary for event '{ext_id}' must not be empty")
        ev_date = check_date(raw.get("event_date"))
        category = _category(raw.get("category"))
        status = str(raw["status"]).strip() if raw.get("status") is not None else None
        kb = str(raw["kb"]).strip() if raw.get("kb") is not None else None
        attrs = raw.get("attributes") or {}
        if not isinstance(attrs, dict):
            raise ValueError(f"attributes for event '{ext_id}' must be a JSON object")
        targets = raw.get("entities") or []
        if not isinstance(targets, list) or not targets:
            raise ValueError(f"event '{ext_id}' must name at least one entity")
        clean_targets: list[tuple[str, str]] = []
        for t in targets:
            clean_targets.append((check_type(str(t.get("type", ""))), check_segment("key", str(t.get("key", "")))))
        clean_targets = sorted(set(clean_targets))
        prepared.append({
            "external_id": ext_id,
            "event_date": ev_date,
            "category": category,
            "summary": summary,
            **_event_amounts(ext_id, raw, clean_targets),
            "status": status or None,
            "kb": kb or None,
            "attributes": _json(attrs),
            "entities": clean_targets,
            "references": _normalize_event_refs(raw.get("references")),
        })

    now = _now()

    def tx(con):
        created = updated = unchanged = 0
        unresolved: list[dict] = []
        for item in prepared:
            resolved_ids: list[int] = []
            for e_type, e_key in item["entities"]:
                row = con.execute("SELECT id FROM entity WHERE type = ? AND key = ?", (e_type, e_key)).fetchone()
                if row is None:
                    unresolved.append({"external_id": item["external_id"], "type": e_type, "key": e_key})
                else:
                    resolved_ids.append(row[0])
            resolved_ids.sort()

            existing = con.execute(
                """SELECT id, kb, event_date, category, summary, status, attributes, quantity, unit, value, currency
                   FROM entity_event WHERE origin = 'erp' AND external_id = ?""",
                (item["external_id"],),
            ).fetchone()

            if existing is None:
                con.execute(
                    """INSERT INTO entity_event
                         (origin, external_id, kb, event_date, date_source, category, summary, status, attributes,
                          quantity, unit, value, currency, created_at, updated_at)
                       VALUES ('erp', ?, ?, ?, 'erp', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        item["external_id"],
                        item["kb"],
                        item["event_date"],
                        item["category"],
                        item["summary"],
                        item["status"],
                        item["attributes"],
                        item["quantity"],
                        item["unit"],
                        item["value"],
                        item["currency"],
                        now,
                        now,
                    ),
                )
                event_id = con.execute(
                    "SELECT id FROM entity_event WHERE origin = 'erp' AND external_id = ?",
                    (item["external_id"],),
                ).fetchone()[0]
                for eid in resolved_ids:
                    con.execute("INSERT INTO entity_event_entity VALUES (?, ?)", (event_id, eid))
                for ref in item["references"]:
                    con.execute(
                        "INSERT INTO entity_event_ref (event_id, ref, ref_norm, ref_type, match_mode)"
                        " VALUES (?, ?, ?, ?, ?)",
                        (event_id, ref["ref"], ref["ref_norm"], ref["ref_type"], ref["match_mode"]),
                    )
                created += 1
                continue

            event_id = existing[0]
            existing_entities = sorted(
                r[0]
                for r in con.execute(
                    "SELECT entity_id FROM entity_event_entity WHERE event_id = ?", (event_id,)
                ).fetchall()
            )
            existing_refs = [
                {"ref": r[0], "ref_norm": r[1], "ref_type": r[2], "match_mode": r[3]}
                for r in con.execute(
                    "SELECT ref, ref_norm, ref_type, match_mode FROM entity_event_ref"
                    " WHERE event_id = ? ORDER BY ref",
                    (event_id,),
                ).fetchall()
            ]
            same_fields = (
                existing[1] == item["kb"]
                and existing[2] == item["event_date"]
                and existing[3] == item["category"]
                and existing[4] == item["summary"]
                and existing[5] == item["status"]
                and existing[6] == item["attributes"]
                and tuple(existing[7:]) == (item["quantity"], item["unit"], item["value"], item["currency"])
            )
            if same_fields and existing_entities == resolved_ids and existing_refs == item["references"]:
                unchanged += 1
                continue

            con.execute(
                """UPDATE entity_event
                   SET kb = ?, event_date = ?, category = ?, summary = ?, status = ?, attributes = ?,
                       quantity = ?, unit = ?, value = ?, currency = ?, updated_at = ?
                   WHERE id = ?""",
                (
                    item["kb"],
                    item["event_date"],
                    item["category"],
                    item["summary"],
                    item["status"],
                    item["attributes"],
                    item["quantity"],
                    item["unit"],
                    item["value"],
                    item["currency"],
                    now,
                    event_id,
                ),
            )
            if existing_entities != resolved_ids:
                con.execute("DELETE FROM entity_event_entity WHERE event_id = ?", (event_id,))
                for eid in resolved_ids:
                    con.execute("INSERT INTO entity_event_entity VALUES (?, ?)", (event_id, eid))
            if existing_refs != item["references"]:
                con.execute("DELETE FROM entity_event_ref WHERE event_id = ?", (event_id,))
                for ref in item["references"]:
                    con.execute(
                        "INSERT INTO entity_event_ref (event_id, ref, ref_norm, ref_type, match_mode)"
                        " VALUES (?, ?, ?, ?, ?)",
                        (event_id, ref["ref"], ref["ref_norm"], ref["ref_type"], ref["match_mode"]),
                    )
            updated += 1

        return {
            "created": created,
            "updated": updated,
            "unchanged": unchanged,
            "unresolved_entities": unresolved,
        }

    return db.run(tx)


def delete_erp_event(external_id: str) -> bool:
    ext = check_segment("external_id", external_id)

    def tx(con):
        row = con.execute(
            "SELECT id FROM entity_event WHERE origin = 'erp' AND external_id = ?", (ext,)
        ).fetchone()
        if row is None:
            return False
        event_id = row[0]
        con.execute("DELETE FROM entity_event_entity WHERE event_id = ?", (event_id,))
        con.execute("DELETE FROM entity_event_ref WHERE event_id = ?", (event_id,))
        con.execute("DELETE FROM entity_event WHERE id = ?", (event_id,))
        return True

    return db.run(tx)


def list_events(
    entity_type: str | None = None,
    entity_key: str | None = None,
    origin: Literal["erp", "document"] | None = None,
    kb: str | None = None,
    allowed_kbs: list[str] | None = None,
    limit: int = 100,
    from_year: int | None = None,
    to_year: int | None = None,
) -> list[dict]:
    if (entity_type is None) != (entity_key is None):
        raise ValueError("provide both entity_type and entity_key, or neither")
    cap = max(1, min(limit, 500))

    def tx(con):
        where: list[str] = []
        params: list[Any] = []
        join = ""
        if entity_type is not None and entity_key is not None:
            row = con.execute("SELECT id FROM entity WHERE type = ? AND key = ?", (entity_type, entity_key)).fetchone()
            if row is None:
                raise LookupError(f"unknown {entity_type} '{entity_key}'")
            join = " JOIN entity_event_entity ee ON ee.event_id = ev.id"
            where.append("ee.entity_id = ?")
            params.append(row[0])
        if origin is not None:
            where.append("ev.origin = ?")
            params.append(origin)
        if kb is not None:
            where.append("(ev.kb IS NULL OR ev.kb = ?)")
            params.append(kb)
        elif allowed_kbs is not None:
            if allowed_kbs:
                marks = ",".join("?" for _ in allowed_kbs)
                where.append(f"(ev.kb IS NULL OR ev.kb IN ({marks}))")
                params.extend(allowed_kbs)
            else:
                where.append("ev.kb IS NULL")
        if from_year is not None:
            # Undated events come with the open-ended range, so they show once.
            where.append("ev.event_date >= ?" if to_year else "(ev.event_date >= ? OR ev.event_date IS NULL)")
            params.append(f"{from_year:04d}")
        if to_year is not None:
            where.append("ev.event_date < ?")
            params.append(f"{to_year + 1:04d}")

        figures = _sales_figures(con)
        where.append(_visible(con))
        rows = con.execute(
            f"""SELECT ev.id, ev.origin, ev.external_id, ev.kb, ev.doc, ev.chunk_id,
                       ev.event_date, ev.date_source, ev.category, ev.summary, ev.status,
                       ev.attributes, ev.created_at, ev.updated_at, ev.quantity, ev.unit, ev.value, ev.currency
                FROM entity_event ev{join} WHERE {' AND '.join(where)}
                ORDER BY ev.event_date DESC, ev.id DESC
                LIMIT ?""",
            [*params, cap],
        ).fetchall()
        if not rows:
            return []

        event_ids = [r[0] for r in rows]
        marks = ",".join("?" for _ in event_ids)
        ev_entities: dict[int, list[dict]] = {eid: [] for eid in event_ids}
        for ev_id, e_type, e_key, e_label in con.execute(
            f"""SELECT ee.event_id, n.type, n.key, n.label
                FROM entity_event_entity ee JOIN entity n ON n.id = ee.entity_id
                WHERE ee.event_id IN ({marks}) ORDER BY n.type, n.key""",
            event_ids,
        ).fetchall():
            ev_entities[ev_id].append({"type": e_type, "key": e_key, "label": e_label})

        ev_refs: dict[int, list[dict]] = {eid: [] for eid in event_ids}
        for ev_id, ref, ref_type, mode in con.execute(
            f"SELECT event_id, ref, ref_type, match_mode FROM entity_event_ref"
            f" WHERE event_id IN ({marks}) ORDER BY ref",
            event_ids,
        ).fetchall():
            ev_refs[ev_id].append({"ref": ref, "ref_type": ref_type, "match_mode": mode})

        return [
            {
                "id": r[0],
                "origin": r[1],
                "external_id": r[2],
                "kb": r[3],
                "doc": r[4],
                "chunk_id": r[5],
                "event_date": r[6],
                "date_source": r[7],
                "category": r[8],
                "summary": r[9],
                "quantity": r[14],
                "unit": r[15],
                "value": r[16] if figures else None,
                "currency": r[17] if figures else None,
                "status": r[10],
                "attributes": json.loads(r[11]),
                "created_at": r[12],
                "updated_at": r[13],
                "entities": ev_entities[r[0]],
                "references": ev_refs[r[0]],
            }
            for r in rows
        ]

    return db.run(tx)


# ── Explicit entity <-> document links ───────────────────────────────────────


def _doc_date_from_meta(meta_json: str) -> str | None:
    meta = json.loads(meta_json)
    for field in ("document_released_at", "document_created_at"):
        val = meta.get(field)
        if isinstance(val, str) and len(val) >= 10:
            try:
                return date.fromisoformat(val[:10]).isoformat()
            except ValueError:
                continue
    return None


def set_explicit_documents(kb: str, type_: str, key: str, doc_ids: list[str]) -> dict:
    """Replace `source='api'` document links for `(kb, type, key)` with the
    current versions of `doc_ids`. Unknown or deleted DMS doc IDs are reported
    in `unresolved_doc_ids`."""
    t = check_type(type_)
    k = check_segment("key", key)
    clean_ids = _clean_str_list(doc_ids, "doc_ids")
    now = _now()

    def tx(con):
        row = con.execute("SELECT id FROM entity WHERE type = ? AND key = ?", (t, k)).fetchone()
        if row is None:
            raise LookupError(f"unknown {t} '{k}'")
        entity_id = row[0]

        resolved: list[tuple[str, str, str | None]] = []
        unresolved: list[str] = []
        for did in clean_ids:
            ver = con.execute(
                """SELECT revision, version, filename, metadata
                   FROM document_version
                   WHERE kb = ? AND doc_id = ? AND current = 1 AND status != 'deleted'
                   LIMIT 1""",
                (kb, did),
            ).fetchone()
            if ver is None:
                # Fall back to latest non-deleted version (e.g. pushed and still pending).
                ver = con.execute(
                    """SELECT revision, version, filename, metadata
                       FROM document_version
                       WHERE kb = ? AND doc_id = ? AND status != 'deleted'
                       ORDER BY updated_at DESC LIMIT 1""",
                    (kb, did),
                ).fetchone()
            if ver is None:
                unresolved.append(did)
                continue
            doc = intake.doc_path(did, ver[0], ver[1], ver[2])
            resolved.append((doc, did, _doc_date_from_meta(ver[3])))

        prev_docs = [
            r[0]
            for r in con.execute(
                "SELECT doc FROM entity_document WHERE kb = ? AND entity_id = ? AND source = 'api'",
                (kb, entity_id),
            ).fetchall()
        ]
        removed = con.execute(
            "DELETE FROM entity_document WHERE kb = ? AND entity_id = ? AND source = 'api'",
            (kb, entity_id),
        ).rowcount

        for doc, did, doc_date in resolved:
            con.execute(
                """INSERT INTO entity_document
                     (kb, doc, doc_id, entity_id, role, source, confidence, match_count, match_share, doc_date, updated_at)
                   VALUES (?, ?, ?, ?, 'subject', 'api', 1.0, 0, NULL, ?, ?)
                   ON CONFLICT (kb, doc, entity_id) DO UPDATE SET
                     doc_id = excluded.doc_id,
                     role = 'subject',
                     source = 'api',
                     confidence = 1.0,
                     doc_date = excluded.doc_date,
                     updated_at = excluded.updated_at""",
                (kb, doc, did, entity_id, doc_date, now),
            )

        return {
            "kb": kb,
            "type": t,
            "key": k,
            "linked": len(resolved),
            "removed": removed,
            "documents": [{"doc_id": did, "doc": doc, "doc_date": doc_date} for doc, did, doc_date in resolved],
            "removed_docs": sorted(set(prev_docs) - {doc for doc, _, _ in resolved}),
            "unresolved_doc_ids": unresolved,
        }

    return db.run(tx)


def list_entity_documents(kb: str, type_: str, key: str) -> list[dict]:
    """Documents linked to an entity within one KB, newest first."""
    def tx(con):
        row = con.execute("SELECT id FROM entity WHERE type = ? AND key = ?", (type_, key)).fetchone()
        if row is None:
            raise LookupError(f"unknown {type_} '{key}'")
        rows = con.execute(
            """SELECT doc, doc_id, role, source, confidence, match_count, match_share, doc_date, updated_at
               FROM entity_document
               WHERE kb = ? AND entity_id = ?
               ORDER BY doc_date DESC, role DESC, confidence DESC, doc ASC""",
            (kb, row[0]),
        ).fetchall()
        return [
            {
                "doc": r[0],
                "doc_id": r[1],
                "role": r[2],
                "source": r[3],
                "confidence": r[4],
                "match_count": r[5],
                "match_share": r[6],
                "doc_date": r[7],
                "updated_at": r[8],
            }
            for r in rows
        ]

    return db.run(tx)


# ── Autocomplete (`@` mentions), Timeline, and Entity-scoped Retrieval ───────


MAX_SCOPE_ENTITIES = 10


def filter_clause(entity_refs: list[dict[str, Any]], include_mentions: bool = False) -> dict[str, Any]:
    """OpenSearch filter clause keeping hybrid search inside one or more master
    data objects (`entities_subject`, plus `entities_mention` when asked)."""
    tags = [f"{e['type']}:{e['key']}" for e in entity_refs]
    if not include_mentions:
        return {"terms": {"entities_subject": tags}}
    return {
        "bool": {
            "should": [
                {"terms": {"entities_subject": tags}},
                {"terms": {"entities_mention": tags}},
            ],
            "minimum_should_match": 1,
        }
    }


def resolve_scope(entity_refs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate and deduplicate entity scope references, enriching each with
    its label and type_label from Turso. Raises ValueError for unknown entities
    or too many entities. Blocking."""
    if len(entity_refs) > MAX_SCOPE_ENTITIES:
        raise ValueError(f"at most {MAX_SCOPE_ENTITIES} entities per conversation")
    seen: set[tuple[str, str]] = set()
    ordered: list[tuple[str, str]] = []
    for item in entity_refs:
        pair = (check_type(str(item["type"])), check_segment("key", str(item["key"])))
        if pair not in seen:
            seen.add(pair)
            ordered.append(pair)
    if not ordered:
        return []

    def tx(con):
        out: list[dict[str, Any]] = []
        for etype, ekey in ordered:
            row = con.execute(
                """SELECT e.id, e.type, t.label, e.key, e.label
                   FROM entity e JOIN entity_type t ON t.type = e.type
                   WHERE e.type = ? AND e.key = ?""",
                (etype, ekey),
            ).fetchone()
            if row is None:
                raise ValueError(f"unknown {etype} '{ekey}'")
            out.append({"type": row[1], "type_label": row[2], "key": row[3], "label": row[4]})
        return out

    return db.run(tx)


def suggest(kb: str, query: str = "", type_: str | None = None, limit: int = 12) -> list[dict[str, Any]]:
    """Fast Turso autocomplete for `@` mentions in `kb`: matches active
    entities by key, normalized key, aliases or label, ranked by match strength
    then linked document count in `kb`. Blocking."""
    if type_ is not None:
        type_ = check_type(type_)
    cap = max(1, min(limit, 50))
    q_raw = query.strip()
    q_low = q_raw.casefold()
    q_norm = norm(q_raw)

    def tx(con):
        type_labels = {r[0]: r[1] for r in con.execute("SELECT type, label FROM entity_type").fetchall()}
        where = ["active = 1"]
        params: list[Any] = []
        if type_ is not None:
            where.append("type = ?")
            params.append(type_)
        ent_rows = con.execute(
            f"SELECT id, type, key, key_norm, label, status FROM entity WHERE {' AND '.join(where)}",
            params,
        ).fetchall()
        if not ent_rows:
            return []
        alias_map: dict[int, list[tuple[str, str]]] = {}
        for eid, alias, anorm in con.execute(
            "SELECT entity_id, alias, alias_norm FROM entity_alias ORDER BY alias"
        ).fetchall():
            alias_map.setdefault(eid, []).append((alias, anorm))
        doc_counts = {
            r[0]: r[1]
            for r in con.execute(
                "SELECT entity_id, count(*) FROM entity_document WHERE kb = ? GROUP BY entity_id", (kb,)
            ).fetchall()
        }
        ev_counts = {
            r[0]: r[1]
            for r in con.execute(
                f"""SELECT ee.entity_id, count(*)
                   FROM entity_event_entity ee JOIN entity_event ev ON ev.id = ee.event_id
                   WHERE ev.origin = 'erp' AND (ev.kb IS NULL OR ev.kb = ?) AND {_visible(con)}
                   GROUP BY ee.entity_id""",
                (kb,),
            ).fetchall()
        }
        return type_labels, ent_rows, alias_map, doc_counts, ev_counts

    data = db.run(tx)
    if not data:
        return []
    type_labels, ent_rows, alias_map, doc_counts, ev_counts = data

    scored: list[tuple[int, int, str, dict[str, Any]]] = []
    for eid, etype, key, knorm, label, status in ent_rows:
        aliases = alias_map.get(eid, [])
        matched_alias: str | None = None
        if not q_raw:
            rank = 0
        else:
            k_low = key.casefold()
            l_low = (label or "").casefold()
            if (q_norm and knorm == q_norm) or k_low == q_low:
                rank = 100
            elif any((q_norm and an == q_norm) or a.casefold() == q_low for a, an in aliases):
                rank = 95
                matched_alias = next(a for a, an in aliases if (q_norm and an == q_norm) or a.casefold() == q_low)
            elif (q_norm and knorm.startswith(q_norm)) or k_low.startswith(q_low):
                rank = 85
            elif any((q_norm and an.startswith(q_norm)) or a.casefold().startswith(q_low) for a, an in aliases):
                rank = 80
                matched_alias = next(
                    a for a, an in aliases if (q_norm and an.startswith(q_norm)) or a.casefold().startswith(q_low)
                )
            elif l_low.startswith(q_low):
                rank = 70
            elif q_low in k_low or (q_norm and q_norm in knorm):
                rank = 60
            elif q_low in l_low:
                rank = 50
            elif any(q_low in a.casefold() or (q_norm and q_norm in an) for a, an in aliases):
                rank = 45
                matched_alias = next(
                    a for a, an in aliases if q_low in a.casefold() or (q_norm and q_norm in an)
                )
            else:
                continue

        docs_n = doc_counts.get(eid, 0)
        ev_n = ev_counts.get(eid, 0)
        scored.append((
            -rank,
            -(docs_n + ev_n),
            key,
            {
                "type": etype,
                "type_label": type_labels.get(etype, etype),
                "key": key,
                "label": label,
                "status": status,
                "aliases": [a for a, _ in aliases],
                "matched_alias": matched_alias,
                "documents": docs_n,
                "events": ev_n,
            },
        ))

    scored.sort(key=lambda item: (item[0], item[1], item[2]))
    return [item[3] for item in scored[:cap]]


def objects_for_search(kb: str, query: str, docs: list[str], limit: int = 6) -> list[dict[str, Any]]:
    """The objects a document search shows: first those the query names (a key,
    alias, label or ERP reference among its words, or the query as part of one),
    then the subjects of the documents found, by how many of them. Blocking."""
    words = _WORD_RE.findall(query)[:40]
    # Runs of up to four words, as names and spaced numbers ("M 47119") have several.
    grams = {norm(" ".join(words[i : i + n])) for n in range(1, 5) for i in range(len(words) - n + 1)} - {""}
    partial = suggest(kb, query, limit=limit) if len(norm(query)) >= 3 else []

    def tx(con):
        ids: list[int] = []
        if grams:
            marks = ",".join("?" for _ in grams)
            ids += [r[0] for r in con.execute(
                f"SELECT id FROM entity WHERE key_norm IN ({marks}) AND match_mode != 'metadata_only' ORDER BY key",
                [*grams]).fetchall()]
            ids += [r[0] for r in con.execute(
                f"SELECT entity_id FROM entity_alias WHERE alias_norm IN ({marks}) AND match_mode != 'metadata_only'"
                " ORDER BY alias", [*grams]).fetchall()]
            ids += [r[0] for r in con.execute(
                "SELECT id, label FROM entity WHERE active = 1 AND label IS NOT NULL ORDER BY key"
                ).fetchall() if norm(r[1]) in grams]
            ids += [r[0] for r in con.execute(
                f"""SELECT ee.entity_id FROM entity_event_ref r
                    JOIN entity_event ev ON ev.id = r.event_id
                    JOIN entity_event_entity ee ON ee.event_id = r.event_id
                    WHERE r.ref_norm IN ({marks}) AND (ev.kb IS NULL OR ev.kb = ?) AND {_visible(con)}
                    ORDER BY ee.entity_id""",
                [*grams, kb]).fetchall()]
        for s in partial:
            ids += [r[0] for r in con.execute(
                "SELECT id FROM entity WHERE type = ? AND key = ?", (s["type"], s["key"])).fetchall()]
        named = set(ids)
        if docs:
            marks = ",".join("?" for _ in docs)
            ids += [r[0] for r in con.execute(
                f"""SELECT entity_id, count(*) AS n FROM entity_document
                    WHERE kb = ? AND role = 'subject' AND doc IN ({marks})
                    GROUP BY entity_id ORDER BY n DESC, entity_id""", [kb, *docs]).fetchall()]
        out: list[dict[str, Any]] = []
        for eid in dict.fromkeys(ids):
            row = con.execute(
                f"""SELECT e.type, t.label, e.key, e.label, e.status,
                          (SELECT count(*) FROM entity_document d WHERE d.kb = ? AND d.entity_id = e.id),
                          (SELECT count(*) FROM entity_event_entity ee JOIN entity_event ev ON ev.id = ee.event_id
                           WHERE ee.entity_id = e.id AND ev.origin = 'erp' AND (ev.kb IS NULL OR ev.kb = ?)
                             AND {_visible(con)})
                   FROM entity e JOIN entity_type t ON t.type = e.type WHERE e.id = ? AND e.active = 1""",
                (kb, kb, eid)).fetchone()
            if row is None:
                continue
            fields = ("type", "type_label", "key", "label", "status", "documents", "events")
            out.append({**dict(zip(fields, row)), "named": eid in named})
            if len(out) == limit:
                break
        return out

    return db.run(tx)


def years(kb: str, entity_id: int, include_mentions: bool = True) -> list[dict[str, Any]]:
    """An entity's timeline per year, the latest first, counted over everything
    in the KB: its ERP events, documents and extracted events, and its sales
    orders (lines of one order count once). `quantities` per unit are what was
    delivered less what came back, `sales` per currency what was invoiced less
    what was credited, each in the year it happened; neither adds up across
    units or currencies. The categories give the direction, so a credit note
    pushed as a negative amount counts the same. `without_quantity` counts the
    deliveries and returns the quantities leave out. A year without anything
    between two others is listed too; undated entries are not. Blocking."""

    def load(con):
        events = con.execute(
            f"""SELECT ev.event_date, ev.origin, ev.category, ev.quantity, ev.unit, ev.value, ev.currency,
                       coalesce((SELECT min(r.ref) FROM entity_event_ref r
                                 WHERE r.event_id = ev.id AND r.ref_type = 'sales_order'), ev.external_id)
                FROM entity_event ev JOIN entity_event_entity ee ON ee.event_id = ev.id
                WHERE ee.entity_id = ? AND ev.event_date IS NOT NULL AND (ev.kb IS NULL OR ev.kb = ?)
                  AND {_visible(con)}""",
            (entity_id, kb),
        ).fetchall()
        documents = con.execute(
            f"""SELECT substr(doc_date, 1, 4), count(*) FROM entity_document
                WHERE entity_id = ? AND kb = ? AND doc_date IS NOT NULL
                {"" if include_mentions else "AND role = 'subject'"} GROUP BY 1""",
            (entity_id, kb),
        ).fetchall()
        return events, documents, _sales_figures(con)

    events, documents, figures = db.run(load)
    found: dict[int, dict[str, Any]] = {}

    def of(year: str) -> dict[str, Any]:
        return found.setdefault(int(year), {"erp": 0, "document": 0, "linked": 0, "orders": set(), "without": 0,
                                            "quantities": {}, "sales": {}})

    for year, n in documents:
        of(year)["linked"] = n
    for day, origin, category, quantity, unit, value, currency, order in events:
        y = of(day[:4])
        y[origin] += 1
        if origin != "erp":
            continue
        match category:
            case "sales_order":
                y["orders"].add(order)
            case "delivery" | "rma" if quantity is None:
                y["without"] += 1
            case "delivery" | "rma":
                y["quantities"].setdefault(unit, {"delivery": 0, "rma": 0})[category] += abs(quantity)
            case "invoice" | "credit_note" if figures and value is not None:
                y["sales"].setdefault(currency, {"invoice": 0, "credit_note": 0})[category] += abs(value)

    out = []
    for year in range(max(found, default=0), min(found, default=1) - 1, -1):
        y = of(str(year))
        out.append({
            "year": year,
            "erp_events": y["erp"],
            "documents": y["linked"],
            "doc_events": y["document"],
            "orders": len(y["orders"]),
            "quantities": [
                {"unit": u, "delivered": round(q["delivery"], 3), "returned": round(q["rma"], 3),
                 "net": round(q["delivery"] - q["rma"], 3)}
                for u, q in sorted(y["quantities"].items(), key=lambda i: i[0] or "")
            ],
            "sales": [
                {"currency": c, "invoiced": round(v["invoice"], 2), "credited": round(v["credit_note"], 2),
                 "net": round(v["invoice"] - v["credit_note"], 2)}
                for c, v in sorted(y["sales"].items())
            ],
            "without_quantity": y["without"],
        })
    return out


def timeline(
    kb: str,
    type_: str,
    key: str,
    include_mentions: bool = True,
    limit: int = 200,
    from_year: int | None = None,
    to_year: int | None = None,
) -> dict[str, Any]:
    """Full KB-scoped Entity Timeline: master data header, aliases, relations,
    precomputed per-KB brief, ERP + document events, and linked documents
    enriched with DMS metadata. `from_year` and `to_year` narrow the events
    and documents (undated ones come when `to_year` is open); the counts and
    `years` always cover everything. Blocking."""
    cap = max(1, min(limit, 500))

    def tx(con):
        row = con.execute(
            """SELECT e.id, e.type, t.label, e.key, e.match_mode, e.label, e.status, e.attributes, e.active, e.updated_at
               FROM entity e JOIN entity_type t ON t.type = e.type
               WHERE e.type = ? AND e.key = ?""",
            (type_, key),
        ).fetchone()
        if row is None:
            raise LookupError(f"unknown {type_} '{key}'")
        eid = row[0]
        amap, rmap = _load_entity_details(con, [eid])
        ent = {
            "id": eid,
            "type": row[1],
            "type_label": row[2],
            "key": row[3],
            "match_mode": row[4],
            "label": row[5],
            "status": row[6],
            "attributes": json.loads(row[7]),
            "active": bool(row[8]),
            "updated_at": row[9],
            "aliases": amap[eid],
            "relations": rmap[eid],
        }

        brief_row = con.execute(
            "SELECT summary, citations, source_watermark, model, updated_at FROM entity_brief"
            " WHERE kb = ? AND entity_id = ?",
            (kb, eid),
        ).fetchone()
        brief = (
            {
                "summary": brief_row[0],
                "citations": json.loads(brief_row[1]),
                "source_watermark": brief_row[2],
                "model": brief_row[3],
                "updated_at": brief_row[4],
            }
            if brief_row
            else None
        )

        doc_rows = con.execute(
            """SELECT doc, doc_id, role, source, confidence, match_count, match_share, doc_date, updated_at
               FROM entity_document
               WHERE kb = ? AND entity_id = ?
               ORDER BY doc_date DESC, role DESC, confidence DESC, doc ASC""",
            (kb, eid),
        ).fetchall()

        # Enrich linked docs with DMS version metadata where pushed.
        ver_by_doc: dict[str, dict[str, Any]] = {}
        for did, rev, ver, fname, meta_json, st, curr in con.execute(
            "SELECT doc_id, revision, version, filename, metadata, status, current"
            " FROM document_version WHERE kb = ? AND status != 'deleted'",
            (kb,),
        ).fetchall():
            dpath = intake.doc_path(did, rev, ver, fname)
            meta = json.loads(meta_json)
            ver_by_doc[dpath] = {
                "title": meta.get("title"),
                "filename": fname,
                "document_type": meta.get("document_type"),
                "revision": rev,
                "version": ver,
                "status": st,
                "current": bool(curr),
                "external_url": meta.get("external_url"),
            }

        subj_count = sum(1 for r in doc_rows if r[2] == "subject")
        ment_count = sum(1 for r in doc_rows if r[2] == "mention")
        documents: list[dict[str, Any]] = []
        for r in doc_rows:
            if not include_mentions and r[2] != "subject":
                continue
            if from_year is not None and (r[7] < f"{from_year:04d}" if r[7] else to_year is not None):
                continue
            if to_year is not None and (r[7] or "") >= f"{to_year + 1:04d}":
                continue
            vinfo = ver_by_doc.get(r[0], {})
            documents.append({
                "doc": r[0],
                "doc_id": r[1],
                "title": vinfo.get("title"),
                "filename": vinfo.get("filename") or r[0].rsplit("/", 1)[-1],
                "document_type": vinfo.get("document_type"),
                "revision": vinfo.get("revision"),
                "version": vinfo.get("version"),
                "dms_status": vinfo.get("status"),
                "current": vinfo.get("current", True),
                "external_url": vinfo.get("external_url"),
                "role": r[2],
                "source": r[3],
                "confidence": r[4],
                "match_count": r[5],
                "match_share": r[6],
                "doc_date": r[7],
                "updated_at": r[8],
            })

        event_counts = dict(con.execute(
            f"""SELECT ev.origin, count(*) FROM entity_event ev JOIN entity_event_entity ee ON ee.event_id = ev.id
               WHERE ee.entity_id = ? AND (ev.kb IS NULL OR ev.kb = ?) AND {_visible(con)} GROUP BY 1""",
            (eid, kb),
        ).fetchall())
        return ent, brief, subj_count, ment_count, documents[:cap], event_counts

    ent, brief, subj_count, ment_count, documents, event_counts = db.run(tx)
    # Query ERP and document events with separate caps so high-volume extracted
    # document events can never truncate older ERP transactions out of the timeline.
    erp_ev_list = list_events(entity_type=type_, entity_key=key, origin="erp", kb=kb, limit=cap,
                              from_year=from_year, to_year=to_year)
    doc_ev_list = list_events(entity_type=type_, entity_key=key, origin="document", kb=kb, limit=cap,
                              from_year=from_year, to_year=to_year)
    ev_list = sorted(
        erp_ev_list + doc_ev_list,
        key=lambda e: (e["event_date"] or "", e["id"]),
        reverse=True,
    )
    per_year = years(kb, ent["id"], include_mentions)

    return {
        "kb": kb,
        "entity": ent,
        "brief": brief,
        "counts": {
            "documents_subject": subj_count,
            "documents_mention": ment_count,
            "erp_events": event_counts.get("erp", 0),
            "doc_events": event_counts.get("document", 0),
            "per_year": [{"year": y["year"], "count": n} for y in per_year
                         if (n := y["erp_events"] + y["documents"] + y["doc_events"])],
        },
        "years": per_year,
        "documents": documents,
        "events": ev_list,
    }


def context_documents(kb: str, entity_refs: list[dict[str, Any]]) -> list[Any]:
    """Build compact, citable Haystack `Document` sources carrying each scoped
    entity's master data, aliases, relations, ERP events and per-KB context
    brief. Appended to an entity-scoped answer's evidence pool so claims about
    ERP transactions or master data can cite a real handle with verbatim quote
    verification. Blocking."""
    from haystack import Document

    out: list[Document] = []
    for ref in entity_refs:
        try:
            tl = timeline(kb, ref["type"], ref["key"], include_mentions=False, limit=10)
        except LookupError:
            continue
        ent = tl["entity"]
        # Fetch all ERP events directly (up to 200) so extracted document events
        # never crowd out older sales orders, batches or RMAs.
        erp_events = list_events(entity_type=ref["type"], entity_key=ref["key"], origin="erp", kb=kb, limit=200)
        brief = tl["brief"]
        if not erp_events and not brief and not ent["attributes"] and not ent["relations"] and not ent["aliases"]:
            continue

        lines = [f"{ent['type_label']}: {ent['key']}" + (f" — {ent['label']}" if ent["label"] else "")]
        if ent["status"]:
            lines.append(f"Status: {ent['status']}")
        if ent["aliases"]:
            alias_str = ", ".join(
                f"{a['alias']} ({a['kind']})" if a["kind"] else a["alias"] for a in ent["aliases"]
            )
            lines.append(f"Aliases: {alias_str}")
        if ent["attributes"]:
            attrs_str = ", ".join(f"{k}: {v}" for k, v in sorted(ent["attributes"].items()))
            lines.append(f"Attributes: {attrs_str}")
        if ent["relations"]:
            rel_lines = []
            for r in ent["relations"]:
                target = f"{r['target_type']}:{r['target_key']}" + (
                    f" ({r['target_label']})" if r.get("target_label") else ""
                )
                if r.get("direction") == "in":
                    rel_lines.append(f"{target} {r['rel']} {ent['key']}")
                else:
                    rel_lines.append(f"{r['rel']} {target}")
            if rel_lines:
                lines.append("Relations: " + "; ".join(rel_lines))
        if brief:
            lines.append("")
            lines.append("Summary:")
            lines.append(brief["summary"])
        if erp_events:
            lines.append("")
            lines.append("ERP events:")
            for ev in erp_events:
                refs = ", ".join(r["ref"] for r in ev["references"])
                date_str = ev["event_date"] or "undated"
                cat = f" [{ev['category']}]" if ev["category"] else ""
                ref_suffix = f" (Ref: {refs})" if refs else ""
                lines.append(f"- {date_str}{cat}: {ev['summary']}{ref_suffix}")

        doc_key = f"entity:{ent['type']}:{ent['key']}"
        title = f"{ent['type_label']} {ent['key']}" + (f" — {ent['label']}" if ent["label"] else "")
        out.append(
            Document(
                id=doc_key,
                content="\n".join(lines),
                score=1.0,
                meta={
                    "kb": kb,
                    "doc": doc_key,
                    "doc_title": title,
                    "headings": [f"{ent['type_label']}: {ent['key']}"],
                    "entity_source": True,
                },
            )
        )
    return out


# ── Admin overview & lifecycle management ────────────────────────────────────


def admin_overview(
    kb: str | None = None,
    type_: str | None = None,
    q: str = "",
    include_inactive: bool = False,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    """Admin overview of registered entity types, per-KB brief coverage, and
    a filterable/paginated table of master-data objects. Blocking."""
    limit = max(1, min(limit, 500))
    offset = max(0, offset)

    def tx(con):
        type_rows = con.execute(
            "SELECT type, label, description, key_pattern, context_words, metadata_fields"
            " FROM entity_type ORDER BY type"
        ).fetchall()
        counts_by_type: dict[str, dict[str, int]] = {}
        for t, active, n in con.execute(
            "SELECT type, active, COUNT(*) FROM entity GROUP BY type, active"
        ).fetchall():
            d = counts_by_type.setdefault(t, {"active": 0, "inactive": 0})
            d["active" if active else "inactive"] = n

        aliases_by_type = dict(
            con.execute(
                "SELECT e.type, COUNT(*) FROM entity_alias a JOIN entity e ON e.id = a.entity_id GROUP BY e.type"
            ).fetchall()
        )
        erp_by_type = dict(
            con.execute(
                """SELECT e.type, COUNT(DISTINCT ev.id)
                   FROM entity_event_entity ee
                   JOIN entity e ON e.id = ee.entity_id
                   JOIN entity_event ev ON ev.id = ee.event_id
                   WHERE ev.origin = 'erp'
                   GROUP BY e.type"""
            ).fetchall()
        )

        types_out = [
            {
                "type": r[0],
                "label": r[1],
                "description": r[2],
                "key_pattern": r[3],
                "context_words": json.loads(r[4]),
                "metadata_fields": json.loads(r[5]),
                "active_count": counts_by_type.get(r[0], {}).get("active", 0),
                "inactive_count": counts_by_type.get(r[0], {}).get("inactive", 0),
                "alias_count": aliases_by_type.get(r[0], 0),
                "erp_event_count": erp_by_type.get(r[0], 0),
            }
            for r in type_rows
        ]

        kb_summary = None
        if kb:
            linked_docs = con.execute(
                "SELECT COUNT(DISTINCT doc) FROM entity_document WHERE kb = ?", (kb,)
            ).fetchone()[0]
            ents_linked = con.execute(
                """SELECT COUNT(DISTINCT e.id) FROM entity e
                   WHERE e.active = 1 AND (
                     e.id IN (SELECT entity_id FROM entity_document WHERE kb = ?)
                     OR e.id IN (
                       SELECT ee.entity_id FROM entity_event_entity ee
                       JOIN entity_event ev ON ev.id = ee.event_id
                       WHERE ev.kb IS NULL OR ev.kb = ?
                     )
                   )""",
                (kb, kb),
            ).fetchone()[0]
            briefs_ready = con.execute(
                "SELECT COUNT(*) FROM entity_brief b JOIN entity e ON e.id = b.entity_id"
                " WHERE b.kb = ? AND e.active = 1",
                (kb,),
            ).fetchone()[0]
            doc_events = con.execute(
                "SELECT COUNT(*) FROM entity_event WHERE origin = 'document' AND kb = ?", (kb,)
            ).fetchone()[0]
            kb_summary = {
                "kb": kb,
                "linked_documents": linked_docs,
                "entities_linked": ents_linked,
                "briefs_ready": briefs_ready,
                "doc_events": doc_events,
            }

        where = ["1 = 1"]
        params: list[Any] = []
        if type_:
            where.append("e.type = ?")
            params.append(type_)
        if not include_inactive:
            where.append("e.active = 1")
        q_clean = q.strip()
        if q_clean:
            like = f"%{q_clean.lower()}%"
            where.append(
                "(LOWER(e.key) LIKE ? OR LOWER(COALESCE(e.label, '')) LIKE ?"
                " OR EXISTS (SELECT 1 FROM entity_alias a WHERE a.entity_id = e.id AND LOWER(a.alias) LIKE ?))"
            )
            params.extend([like, like, like])
        clause = " AND ".join(where)

        total = con.execute(f"SELECT COUNT(*) FROM entity e WHERE {clause}", tuple(params)).fetchone()[0]
        rows = con.execute(
            f"""SELECT e.id, e.type, t.label, e.key, e.label, e.status, e.active, e.updated_at
                FROM entity e JOIN entity_type t ON t.type = e.type
                WHERE {clause}
                ORDER BY e.active DESC, e.type ASC, e.key ASC
                LIMIT ? OFFSET ?""",
            (*params, limit, offset),
        ).fetchall()

        eids = [r[0] for r in rows]
        aliases_map: dict[int, list[str]] = {eid: [] for eid in eids}
        docs_map: dict[int, int] = {}
        erp_map: dict[int, int] = {}
        brief_map: dict[int, str] = {}
        if eids:
            ph = ",".join("?" for _ in eids)
            for eid, alias in con.execute(
                f"SELECT entity_id, alias FROM entity_alias WHERE entity_id IN ({ph}) ORDER BY alias",
                tuple(eids),
            ).fetchall():
                aliases_map[eid].append(alias)
            if kb:
                docs_map = dict(
                    con.execute(
                        f"SELECT entity_id, COUNT(DISTINCT doc) FROM entity_document"
                        f" WHERE kb = ? AND entity_id IN ({ph}) GROUP BY entity_id",
                        (kb, *eids),
                    ).fetchall()
                )
                brief_map = dict(
                    con.execute(
                        f"SELECT entity_id, updated_at FROM entity_brief WHERE kb = ? AND entity_id IN ({ph})",
                        (kb, *eids),
                    ).fetchall()
                )
                erp_map = dict(
                    con.execute(
                        f"""SELECT ee.entity_id, COUNT(DISTINCT ev.id)
                            FROM entity_event_entity ee JOIN entity_event ev ON ev.id = ee.event_id
                            WHERE ev.origin = 'erp' AND (ev.kb IS NULL OR ev.kb = ?)
                              AND ee.entity_id IN ({ph})
                            GROUP BY ee.entity_id""",
                        (kb, *eids),
                    ).fetchall()
                )
            else:
                docs_map = dict(
                    con.execute(
                        f"SELECT entity_id, COUNT(*) FROM entity_document WHERE entity_id IN ({ph}) GROUP BY entity_id",
                        tuple(eids),
                    ).fetchall()
                )
                erp_map = dict(
                    con.execute(
                        f"""SELECT ee.entity_id, COUNT(DISTINCT ev.id)
                            FROM entity_event_entity ee JOIN entity_event ev ON ev.id = ee.event_id
                            WHERE ev.origin = 'erp' AND ee.entity_id IN ({ph})
                            GROUP BY ee.entity_id""",
                        tuple(eids),
                    ).fetchall()
                )

        items = [
            {
                "id": r[0],
                "type": r[1],
                "type_label": r[2],
                "key": r[3],
                "label": r[4],
                "status": r[5],
                "active": bool(r[6]),
                "updated_at": r[7],
                "aliases": aliases_map[r[0]],
                "docs": docs_map.get(r[0], 0),
                "erp_events": erp_map.get(r[0], 0),
                "brief_updated_at": brief_map.get(r[0]),
            }
            for r in rows
        ]
        return {"types": types_out, "kb_summary": kb_summary, "total": total, "items": items}

    return db.run(tx)


def set_entity_active(type_: str, key: str, active: bool) -> dict[str, Any] | None:
    """Activate or deactivate one entity without touching its aliases, attributes or relations. Blocking."""
    t = check_type(type_)
    k = key.strip()
    now = _now()

    def tx(con):
        cur = con.execute(
            "UPDATE entity SET active = ?, updated_at = ? WHERE type = ? AND key = ?",
            (1 if active else 0, now, t, k),
        )
        return cur.rowcount > 0

    if not db.run(tx):
        return None
    return get_entity(t, k)


def _delete_entity_ids(con, eids: list[int]) -> dict[str, int]:
    """Delete all Turso rows owned by `eids` and prune orphaned events."""
    if not eids:
        return {"docs_unlinked": 0, "briefs_deleted": 0, "events_deleted": 0}
    ph = ",".join("?" for _ in eids)
    t_eids = tuple(eids)
    touched_events = [
        r[0]
        for r in con.execute(
            f"SELECT DISTINCT event_id FROM entity_event_entity WHERE entity_id IN ({ph})", t_eids
        ).fetchall()
    ]
    con.execute(f"DELETE FROM entity_alias WHERE entity_id IN ({ph})", t_eids)
    con.execute(f"DELETE FROM entity_edge WHERE src_id IN ({ph}) OR dst_id IN ({ph})", (*t_eids, *t_eids))
    docs_unlinked = con.execute(f"DELETE FROM entity_document WHERE entity_id IN ({ph})", t_eids).rowcount
    con.execute(f"DELETE FROM entity_chunk WHERE entity_id IN ({ph})", t_eids)
    briefs_deleted = con.execute(f"DELETE FROM entity_brief WHERE entity_id IN ({ph})", t_eids).rowcount
    con.execute(f"DELETE FROM entity_event_entity WHERE entity_id IN ({ph})", t_eids)
    events_deleted = 0
    for ev_id in touched_events:
        still = con.execute("SELECT 1 FROM entity_event_entity WHERE event_id = ? LIMIT 1", (ev_id,)).fetchone()
        if still is None:
            con.execute("DELETE FROM entity_event_ref WHERE event_id = ?", (ev_id,))
            con.execute("DELETE FROM entity_event WHERE id = ?", (ev_id,))
            events_deleted += 1
    con.execute(f"DELETE FROM entity WHERE id IN ({ph})", t_eids)
    return {"docs_unlinked": docs_unlinked, "briefs_deleted": briefs_deleted, "events_deleted": events_deleted}


def purge_entity(type_: str, key: str) -> dict[str, Any] | None:
    """Permanently delete one entity and all its links, briefs, and orphaned events in Turso. Blocking."""
    t = check_type(type_)
    k = key.strip()

    def tx(con):
        row = con.execute("SELECT id FROM entity WHERE type = ? AND key = ?", (t, k)).fetchone()
        if row is None:
            return None
        stats = _delete_entity_ids(con, [row[0]])
        return {"id": row[0], "type": t, "key": k, **stats}

    return db.run(tx)


def purge_entity_type(type_: str) -> dict[str, Any] | None:
    """Permanently delete an entity type and every entity belonging to it in Turso. Blocking."""
    t = check_type(type_)

    def tx(con):
        if con.execute("SELECT 1 FROM entity_type WHERE type = ?", (t,)).fetchone() is None:
            return None
        rows = con.execute("SELECT id, key FROM entity WHERE type = ?", (t,)).fetchall()
        eids = [r[0] for r in rows]
        tags = [f"{t}:{r[1]}" for r in rows]
        stats = _delete_entity_ids(con, eids)
        con.execute("DELETE FROM entity_type WHERE type = ?", (t,))
        return {"type": t, "entities_deleted": len(eids), "tags": tags, **stats}

    return db.run(tx)

