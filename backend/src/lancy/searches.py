"""Saved document searches: a user's searches with their results as found,
so the history shows them and opening one shows its result again without
searching. The same search run again (query, KB and options) updates the
saved one rather than adding another. A search belongs to the user who ran it; every lookup names the
user, so another user's search looks like one that does not exist. One whose
KB the user may no longer read is left out the same way. Searching again
replaces its result; deleting one hides it; retention removes them with
conversations (lancy.retention). The table is defined in `lancy.db`.
"""

import json
import uuid
from datetime import UTC, datetime

from lancy import db

_COLUMNS = ["id", "kb", "title", "query", "filters", "include_superseded", "checked", "created_at", "updated_at"]

# The query names the search, up to this length.
TITLE_CHARS = 200


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _search(row, result: str | None = None) -> dict:
    s = dict(zip(_COLUMNS, row))
    s["filters"] = json.loads(s["filters"]) if s["filters"] else {}
    s["include_superseded"] = bool(s["include_superseded"])
    s["checked"] = json.loads(s["checked"]) if s["checked"] else []
    if result is not None:
        s["result"] = json.loads(result)
    return s


def save(user_id: str, kb: str, query: str, filters: dict | None, include_superseded: bool, result: dict) -> dict:
    """The search saved with its result: the user's saved search with the same
    query (whitespace aside) on the same KB with the same options, searched
    again, its name and checked documents kept; else a new one. Blocking."""
    query = " ".join(query.split())
    filters_json = json.dumps(filters, ensure_ascii=False, sort_keys=True) if filters else None
    result_json = json.dumps(result, ensure_ascii=False)
    now = _now()

    def tx(con):
        same = con.execute(
            "SELECT id FROM search WHERE user_id = ? AND kb = ? AND query = ? AND filters IS ? AND include_superseded = ?"
            " AND deleted_at IS NULL ORDER BY updated_at DESC",
            (user_id, kb, query, filters_json, int(include_superseded)),
        ).fetchone()
        if same:
            sid = same[0]
            con.execute("UPDATE search SET result = ?, updated_at = ? WHERE id = ?", (result_json, now, sid))
        else:
            sid = uuid.uuid4().hex
            con.execute(
                "INSERT INTO search (id, user_id, kb, title, query, filters, include_superseded, result, checked,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)",
                (sid, user_id, kb, query[:TITLE_CHARS], query, filters_json, int(include_superseded), result_json,
                 now, now),
            )
        row = con.execute(f"SELECT {', '.join(_COLUMNS)}, result FROM search WHERE id = ?", (sid,)).fetchone()
        return _search(row[:-1], row[-1])

    return db.run(tx)


def get(user_id: str, search_id: str, kbs: set[str]) -> dict | None:
    """The user's search with its result, if it is not deleted and its KB is
    in `kbs` (the KBs the user may read). Blocking."""
    row = db.run(lambda con: con.execute(
        f"SELECT {', '.join(_COLUMNS)}, result FROM search WHERE id = ? AND user_id = ? AND deleted_at IS NULL",
        (search_id, user_id)).fetchone())
    if row is None or row[1] not in kbs:
        return None
    return _search(row[:-1], row[-1])


def list_for(user_id: str, kbs: set[str]) -> list[dict]:
    """The user's searches on KBs in `kbs`, without their results, the most
    recent first. Blocking."""
    rows = db.run(lambda con: con.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM search WHERE user_id = ? AND deleted_at IS NULL ORDER BY updated_at DESC",
        (user_id,)).fetchall())
    return [_search(r) for r in rows if r[1] in kbs]


def searched(search_id: str, result: dict) -> None:
    """Searched again: the new result, now. Blocking."""
    db.run(lambda con: con.execute("UPDATE search SET result = ?, updated_at = ? WHERE id = ?",
                                   (json.dumps(result, ensure_ascii=False), _now(), search_id)))


def set_checked(search_id: str, checked: list[str]) -> None:
    db.run(lambda con: con.execute("UPDATE search SET checked = ? WHERE id = ?",
                                   (json.dumps(checked, ensure_ascii=False) if checked else None, search_id)))


def rename(search_id: str, title: str) -> None:
    db.run(lambda con: con.execute("UPDATE search SET title = ? WHERE id = ?", (title[:TITLE_CHARS], search_id)))


def delete(search_id: str) -> None:
    db.run(lambda con: con.execute("UPDATE search SET deleted_at = ? WHERE id = ?", (_now(), search_id)))
