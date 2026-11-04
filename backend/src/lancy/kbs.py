"""The KB registry and who may read each KB.

A KB is read by the members of its groups (`kb_access`); being an admin does
not grant reading. Every search names the KBs it may read (`readable`), and
`lancy.search` filters on them inside the OpenSearch query, so a passage of
another KB is never scored, let alone returned. A KB the user may not read
looks like one that does not exist.
"""

from datetime import UTC, datetime

from lancy import db
from lancy.auth import User


def register(name: str, title: str) -> None:
    """Create a KB, or change its title. Blocking."""
    db.run(lambda con: con.execute(
        "INSERT INTO kb VALUES (?, ?, ?) ON CONFLICT (name) DO UPDATE SET title = excluded.title",
        (name, title or name, datetime.now(UTC).isoformat(timespec="milliseconds"))))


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
        return (con.execute("SELECT name, title, created_at FROM kb ORDER BY name").fetchall(),
                con.execute("SELECT kb, group_name FROM kb_access ORDER BY group_name").fetchall())
    rows, access = db.run(tx)
    groups: dict[str, list[str]] = {}
    for kb, g in access:
        groups.setdefault(kb, []).append(g)
    return [{"name": n, "title": t, "created_at": c, "groups": groups.get(n, [])} for n, t, c in rows]


def readable(user: User) -> list[dict]:
    """The KBs the user may read, by name and title. Blocking."""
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
