"""API tokens: access for scripts and systems, such as the DMS pushing
documents or a report querying a KB.

A token has two scopes. Its KBs: all of them, present and future (`all_kbs`),
or those listed. Its endpoints: the `SCOPES` it was given, each a set of API
routes; a route refuses a token without its scope (403) and treats a KB
outside the token's KBs like one that does not exist. A token is no user: it
reads no conversations and reaches no admin route. Only the SHA-256 of a
token is stored; the token itself is shown once, when it is created.

Some scopes name endpoints that are planned and not built yet; a token can
carry them now and gains the endpoint when it exists.
"""

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from lancy import db
from lancy.auth import _new_token, _token_hash

PREFIX = "lk_"

# Scope -> whether its endpoints exist yet. The descriptions are the UI's.
SCOPES: dict[str, bool] = {
    "documents:write": True,  # push document versions, set them invalid or valid, delete them, cancel jobs
    "documents:read": True,  # list documents and versions, follow jobs, related documents
    "entities:write": True,  # push master data types, entities, aliases, relations, ERP events and explicit links
    "entities:read": True,  # list master data types, entities, relations and events
    "search": True,  # POST /api/v1/retrieve: ranked passages for a query
    "answer": True,  # POST /api/v1/answer: answers with citations
    "stats": True,  # GET /api/v1/kbs/{kb}/stats: chunk counts and sizes
    "chunks:read": True,  # GET /api/v1/kbs/{kb}/chunks: browse a KB's chunks
    "batch": True,  # batch analysis: questions over whole documents, one or many (lancy.analysis, lancy.batch)
    "openai": False,  # an OpenAI-compatible chat endpoint (planned)
}


@dataclass(frozen=True)
class Token:
    id: str
    label: str
    all_kbs: bool
    kbs: frozenset[str]  # the listed KBs; empty with all_kbs
    scopes: frozenset[str]


LAST_USED_RESOLUTION = timedelta(minutes=5)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def create(label: str, all_kbs: bool, kbs: list[str], scopes: list[str], created_by: str | None) -> tuple[str, str]:
    """A new token; returns its ID and the token, which is shown only here.
    Raises ValueError for an unknown scope or a token without KBs or scopes.
    Blocking."""
    if unknown := set(scopes) - set(SCOPES):
        raise ValueError(f"unknown scopes: {', '.join(sorted(unknown))}")
    if not scopes:
        raise ValueError("a token needs at least one scope")
    if not all_kbs and not kbs:
        raise ValueError("a token needs all KBs or at least one")
    token, token_id = _new_token(PREFIX), uuid.uuid4().hex

    def tx(con):
        con.execute(
            "INSERT INTO api_token (id, token_hash, label, all_kbs, scopes, created_at, created_by)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (token_id, _token_hash(token), label, int(all_kbs), json.dumps(sorted(set(scopes))), _now(), created_by))
        for kb in [] if all_kbs else sorted(set(kbs)):
            con.execute("INSERT INTO api_token_kb VALUES (?, ?)", (token_id, kb))

    db.run(tx)
    return token_id, token


def lookup(token: str) -> Token | None:
    """The token's grant, and its use recorded (to the minutes: a write on
    every request would queue them all behind each other); None for an
    unknown token. Blocking."""
    def tx(con):
        row = con.execute("SELECT id, label, all_kbs, scopes, last_used_at FROM api_token WHERE token_hash = ?",
                          (_token_hash(token),)).fetchone()
        if row is None:
            return None
        kbs = [r[0] for r in con.execute("SELECT kb FROM api_token_kb WHERE token_id = ?", (row[0],))]
        now = datetime.now(UTC)
        if row[4] is None or datetime.fromisoformat(row[4]) < now - LAST_USED_RESOLUTION:
            con.execute("UPDATE api_token SET last_used_at = ? WHERE id = ?", (_now(), row[0]))
        return Token(row[0], row[1], bool(row[2]), frozenset(kbs), frozenset(json.loads(row[3])))

    return db.run(tx)


def kbs_of(t: Token) -> list[str]:
    """The registered KBs the token reaches. Blocking."""
    names = [r[0] for r in db.run(lambda con: con.execute("SELECT name FROM kb ORDER BY name").fetchall())]
    return names if t.all_kbs else [n for n in names if n in t.kbs]


def list_tokens() -> list[dict]:
    """Every token without its secret: label, KBs, scopes, created, last used. Blocking."""
    def tx(con):
        rows = con.execute(
            "SELECT id, label, all_kbs, scopes, created_at, created_by, last_used_at FROM api_token"
            " ORDER BY created_at").fetchall()
        kbs: dict[str, list[str]] = {}
        for token_id, kb in con.execute("SELECT token_id, kb FROM api_token_kb ORDER BY kb"):
            kbs.setdefault(token_id, []).append(kb)
        return rows, kbs

    rows, kbs = db.run(tx)
    return [{"id": r[0], "label": r[1], "all_kbs": bool(r[2]), "kbs": kbs.get(r[0], []),
             "scopes": json.loads(r[3]), "created_at": r[4], "created_by": r[5], "last_used_at": r[6]}
            for r in rows]


def delete(token_id: str) -> bool:
    def tx(con):
        con.execute("DELETE FROM api_token_kb WHERE token_id = ?", (token_id,))
        return con.execute("DELETE FROM api_token WHERE id = ?", (token_id,)).rowcount > 0

    return db.run(tx)
