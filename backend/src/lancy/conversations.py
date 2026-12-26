"""Conversations: a user's questions on one KB, each turn an answer record.

A conversation belongs to the user who started it; every lookup names the
user, so another user's conversation looks like one that does not exist, also
to an admin. Its KB is fixed when it is created; a conversation whose KB the
user may no longer read is left out the same way, since its turns hold that
KB's passages. Its metadata filter (lancy.filters) is fixed with it, and so is
its document scope (`documents`: chosen documents, every turn answered from
them alone; docs/adr/0001-ask-about-documents.md). Deleting a conversation hides it; its answer records stay as
the audit trail. The table is defined in `lancy.db`.
"""

import json
import uuid
from datetime import UTC, datetime

from lancy import db

_COLUMNS = ["id", "kb", "title", "created_at", "updated_at", "filters", "documents",
            "entities", "include_entity_mentions"]

# The first question names the conversation, up to this length.
TITLE_CHARS = 200


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _conversation(row) -> dict:
    c = dict(zip(_COLUMNS, row))
    c["filters"] = json.loads(c["filters"]) if c["filters"] else {}
    c["documents"] = json.loads(c["documents"]) if c["documents"] else []
    c["entities"] = json.loads(c["entities"]) if c["entities"] else []
    c["include_entity_mentions"] = bool(c["include_entity_mentions"])
    return c


def create(
    user_id: str,
    kb: str,
    filters: dict | None = None,
    documents: list[str] | None = None,
    entities: list[dict] | None = None,
    include_entity_mentions: bool = False,
) -> dict:
    """A new, empty conversation; `filters` as `lancy.filters.dump` gives it,
    `documents` or `entities` its scope (checked by the caller). Blocking."""
    now = _now()
    row = (
        uuid.uuid4().hex,
        kb,
        "",
        now,
        now,
        json.dumps(filters, ensure_ascii=False) if filters else None,
        json.dumps(documents, ensure_ascii=False) if documents else None,
        json.dumps(entities, ensure_ascii=False) if entities else None,
        int(include_entity_mentions) if entities else 0,
    )
    db.run(lambda con: con.execute(
        "INSERT INTO conversation"
        " (id, user_id, kb, title, created_at, updated_at, filters, documents, entities, include_entity_mentions)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (row[0], user_id, *row[1:])))
    return _conversation(row) | {"turns": 0}


def get(user_id: str, conversation_id: str, kbs: set[str]) -> dict | None:
    """The user's conversation, if it is not deleted and its KB is in `kbs`
    (the KBs the user may read). Blocking."""
    row = db.run(lambda con: con.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM conversation WHERE id = ? AND user_id = ? AND deleted_at IS NULL",
        (conversation_id, user_id)).fetchone())
    if row is None or row[1] not in kbs:
        return None
    return _conversation(row)


def list_for(user_id: str, kbs: set[str]) -> list[dict]:
    """The user's conversations with at least one turn, on KBs in `kbs`, the
    most recent first, each with its number of turns. Blocking."""
    rows = db.run(lambda con: con.execute(
        f"SELECT {', '.join('c.' + c for c in _COLUMNS)}, COUNT(r.id) FROM conversation c"
        " JOIN answer_record r ON r.conversation_id = c.id"
        " WHERE c.user_id = ? AND c.deleted_at IS NULL GROUP BY c.id ORDER BY c.updated_at DESC",
        (user_id,)).fetchall())
    return [_conversation(r[:-1]) | {"turns": r[-1]} for r in rows if r[1] in kbs]


def turn_added(conversation_id: str, question: str) -> None:
    """After an answer: the conversation was used now; the first question names it. Blocking."""
    db.run(lambda con: con.execute(
        "UPDATE conversation SET updated_at = ?, title = CASE WHEN title = '' THEN ? ELSE title END WHERE id = ?",
        (_now(), " ".join(question.split())[:TITLE_CHARS], conversation_id)))


def rename(conversation_id: str, title: str) -> None:
    db.run(lambda con: con.execute("UPDATE conversation SET title = ? WHERE id = ?",
                                   (title[:TITLE_CHARS], conversation_id)))


def delete(conversation_id: str) -> None:
    db.run(lambda con: con.execute("UPDATE conversation SET deleted_at = ? WHERE id = ?", (_now(), conversation_id)))
