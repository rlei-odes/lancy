"""The KB registry and who may read each KB.

A KB is read by the members of its groups (`kb_access`); being an admin does
not grant reading. Every search names the KBs it may read (`readable`), and
`lancy.search` filters on them inside the OpenSearch query, so a passage of
another KB is never scored, let alone returned. A KB the user may not read
looks like one that does not exist.
"""

import json
from datetime import UTC, datetime

from lancy import db, filters, intake, tokens
from lancy.auth import User
from lancy.config import settings


def register(name: str, title: str, rerank_instruction: str | None = None) -> None:
    """Create a KB, or change its title and reranker instruction (None: the
    deployment's). Raises ValueError on a name that cannot be a folder of
    its own. Blocking."""
    intake.check_segment(name, "KB name")
    db.run(lambda con: con.execute(
        "INSERT INTO kb (name, title, created_at, rerank_instruction) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (name) DO UPDATE SET title = excluded.title, rerank_instruction = excluded.rerank_instruction",
        (name, title or name, datetime.now(UTC).isoformat(timespec="milliseconds"), rerank_instruction or None)))


def rerank_instruction(name: str) -> str:
    """What the reranker judges this KB's passages by: the KB's own
    instruction, or the deployment's. Blocking."""
    row = db.run(lambda con: con.execute("SELECT rerank_instruction FROM kb WHERE name = ?", (name,)).fetchone())
    return (row[0] if row and row[0] else None) or settings().rerank_instruction


def kb_filters(name: str) -> list[filters.KbFilter]:
    """The metadata fields the KB offers as filters (lancy.filters). Blocking."""
    row = db.run(lambda con: con.execute("SELECT filters FROM kb WHERE name = ?", (name,)).fetchone())
    return [filters.KbFilter(**f) for f in json.loads(row[0])] if row and row[0] else []


def set_filters(name: str, offered: list[filters.KbFilter]) -> bool:
    """Replace the KB's filters; False when there is no such KB. Blocking."""
    filters.check_config(offered)
    value = json.dumps([f.model_dump() for f in offered]) if offered else None
    return db.run(lambda con: con.execute("UPDATE kb SET filters = ? WHERE name = ?", (value, name)).rowcount) > 0


def exists(name: str) -> bool:
    return db.run(lambda con: con.execute("SELECT 1 FROM kb WHERE name = ?", (name,)).fetchone()) is not None


def set_groups(name: str, groups: list[str]) -> bool:
    """Replace the groups that may read a KB; False when there is no such KB. Blocking."""
    def tx(con):
        if not con.execute("SELECT 1 FROM kb WHERE name = ?", (name,)).fetchone():
            return False
        con.execute("DELETE FROM kb_access WHERE kb = ?", (name,))
        for g in sorted({g.casefold() for g in groups}):
            con.execute("INSERT INTO kb_access VALUES (?, ?)", (name, g))
        return True
    return db.run(tx)


def list_kbs() -> list[dict]:
    """Every KB with its groups (admin)."""
    def tx(con):
        return (con.execute("SELECT name, title, created_at, rerank_instruction, filters FROM kb ORDER BY name").fetchall(),
                con.execute("SELECT kb, group_name FROM kb_access ORDER BY group_name").fetchall())
    rows, access = db.run(tx)
    groups: dict[str, list[str]] = {}
    for kb, g in access:
        groups.setdefault(kb, []).append(g)
    return [{"name": n, "title": t, "created_at": c, "rerank_instruction": i, "groups": groups.get(n, []),
             "filters": json.loads(f) if f else []}
            for n, t, c, i, f in rows]


def known_groups() -> list[str]:
    """Every group Lancy has seen: users' groups as of their last login, local
    accounts' groups, and the groups KBs grant access to. Blocking."""
    rows = db.run(lambda con: con.execute(
        "SELECT group_name FROM user_group UNION SELECT group_name FROM kb_access ORDER BY 1").fetchall())
    return [r[0] for r in rows]


def readable(user: User) -> list[dict]:
    """The KBs the user may read, by name and title: by their groups, or an
    API token's KBs. Blocking."""
    if user.token is not None:
        names = set(tokens.kbs_of(user.token))
        return [kb for kb in db.run(lambda con: [{"name": n, "title": t} for n, t in con.execute(
            "SELECT name, title FROM kb ORDER BY name").fetchall()]) if kb["name"] in names]
    if not user.groups:
        return []
    groups = sorted(user.groups)
    rows = db.run(lambda con: con.execute(
        f"SELECT DISTINCT kb.name, kb.title FROM kb JOIN kb_access ON kb_access.kb = kb.name"
        f" WHERE kb_access.group_name IN ({', '.join('?' * len(groups))}) ORDER BY kb.name",
        groups).fetchall())
    return [{"name": n, "title": t} for n, t in rows]


def can_read(user: User, name: str) -> bool:
    return any(kb["name"] == name for kb in readable(user))
