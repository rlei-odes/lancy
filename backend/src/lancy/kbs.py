"""The KB registry and who may read each KB.

A KB is read by the members of its groups (`kb_access`); being an admin does
not grant reading. Every search names the KBs it may read (`readable`), and
`lancy.search` filters on them inside the OpenSearch query, so a passage of
another KB is never scored, let alone returned. A KB the user may not read
looks like one that does not exist.
"""

import asyncio
import json
import shutil
from datetime import UTC, datetime
from urllib.parse import quote

from opensearchpy import AsyncOpenSearch

from lancy import db, entity_linker, filters, intake, originals, tokens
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
    return _offered(row[0] if row else None)


def _offered(value: str | None) -> list[filters.KbFilter]:
    return [filters.KbFilter(**f) for f in json.loads(value)] if value else []


def set_filters(name: str, offered: list[filters.KbFilter]) -> bool:
    """Replace the KB's filters; False when there is no such KB. Blocking."""
    filters.check_config(offered)
    value = json.dumps([f.model_dump() for f in offered]) if offered else None
    return db.run(lambda con: con.execute("UPDATE kb SET filters = ? WHERE name = ?", (value, name)).rowcount) > 0


def document_source(name: str) -> str | None:
    """The document source the KB's originals are fetched from
    (lancy.originals), or None when it keeps its pushed files. Blocking."""
    row = db.run(lambda con: con.execute("SELECT document_source FROM kb WHERE name = ?", (name,)).fetchone())
    return row[0] if row else None


def set_document_source(name: str, source: str | None) -> bool:
    """Fetch the KB's originals from `source`, or keep its pushed files
    (None). False when there is no such KB; ValueError for a source that is
    not configured. Versions pushed before keep their stored files. Blocking."""
    if source is not None and source not in originals.sources():
        raise ValueError(f"no document source {source!r} is configured")
    return db.run(lambda con: con.execute(
        "UPDATE kb SET document_source = ? WHERE name = ?", (source, name)).rowcount) > 0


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
        return (con.execute("SELECT name, title, created_at, rerank_instruction, filters, document_source FROM kb"
                            " ORDER BY name").fetchall(),
                con.execute("SELECT kb, group_name FROM kb_access ORDER BY group_name").fetchall())
    rows, access = db.run(tx)
    groups: dict[str, list[str]] = {}
    for kb, g in access:
        groups.setdefault(kb, []).append(g)
    return [{"name": n, "title": t, "created_at": c, "rerank_instruction": i, "groups": groups.get(n, []),
             "filters": json.loads(f) if f else [], "document_source": d}
            for n, t, c, i, f, d in rows]


def known_groups() -> list[str]:
    """Every group Lancy has seen: users' groups as of their last login, local
    accounts' groups, and the groups KBs grant access to. Blocking."""
    rows = db.run(lambda con: con.execute(
        "SELECT group_name FROM user_group UNION SELECT group_name FROM kb_access ORDER BY 1").fetchall())
    return [r[0] for r in rows]


def readable(user: User) -> list[dict]:
    """The KBs the user may read, by name, title and the filter a new inquiry
    in them starts with: by their groups, or an API token's KBs. Blocking."""
    if user.token is not None:
        names = set(tokens.kbs_of(user.token))
        rows = [r for r in db.run(lambda con: con.execute(
            "SELECT name, title, filters FROM kb ORDER BY name").fetchall()) if r[0] in names]
    elif not user.groups:
        return []
    else:
        groups = sorted(user.groups)
        rows = db.run(lambda con: con.execute(
            f"SELECT DISTINCT kb.name, kb.title, kb.filters FROM kb JOIN kb_access ON kb_access.kb = kb.name"
            f" WHERE kb_access.group_name IN ({', '.join('?' * len(groups))}) ORDER BY kb.name",
            groups).fetchall())
    today = datetime.now().astimezone().date()
    return [{"name": n, "title": t, "default_filters": filters.dump(filters.default_filters(_offered(f), today))}
            for n, t, f in rows]


def can_read(user: User, name: str) -> bool:
    return any(kb["name"] == name for kb in readable(user))


class KbBusy(RuntimeError):
    """A KB with an ingest or batch job queued or running is not deleted."""


def _busy(name: str) -> bool:
    return db.run(lambda con: con.execute(
        "SELECT 1 FROM intake_job WHERE kb = ? AND state IN ('queued', 'running')"
        " UNION ALL SELECT 1 FROM batch_job WHERE kb = ? AND status = 'running' LIMIT 1", (name, name)).fetchone()
    ) is not None


async def delete(os_client: AsyncOpenSearch, name: str) -> dict | None:
    """Delete a KB: its chunks out of the index, its registry entry with the
    groups that read it and the API tokens' grants of it, its intake records
    and pushed files, the originals cached for it alone, its batch jobs.
    Conversations and answer records stay (the audit trail, removed by
    retention); with the KB gone, no user reads
    them. Returns what was removed, or None when there is no such KB. Raises
    KbBusy while an ingest or batch job on it is queued or running. The
    chunks go first, so a failure leaves the KB in place to delete again."""
    if not await asyncio.to_thread(exists, name):
        return None
    if await asyncio.to_thread(_busy, name):
        raise KbBusy(f"an ingest or batch job on KB {name!r} is queued or running")
    response = await os_client.delete_by_query(
        index=settings().index, body={"query": {"term": {"kb": name}}},
        params={"refresh": "true", "ignore_unavailable": "true"},
    )
    chunks = intake._checked("delete the KB's chunks", response)["deleted"]

    def tx(con):
        versions = con.execute("SELECT count(*) FROM document_version WHERE kb = ? AND status != 'deleted'",
                               (name,)).fetchone()[0]
        jobs = con.execute("SELECT count(*) FROM batch_job WHERE kb = ?", (name,)).fetchone()[0]
        # Files no other KB holds: their cached originals go with the KB.
        own = [r[0] for r in con.execute(
            "SELECT DISTINCT content_hash FROM document_version WHERE kb = ? AND content_hash NOT IN"
            " (SELECT content_hash FROM document_version WHERE kb != ?)", (name, name)).fetchall()]
        con.execute("DELETE FROM batch_item WHERE job_id IN (SELECT id FROM batch_job WHERE kb = ?)", (name,))
        for table in ("batch_job", "intake_job", "document_link", "document_version", "api_token_kb", "kb_access"):
            con.execute(f"DELETE FROM {table} WHERE kb = ?", (name,))
        entity_linker.unlink_kb(con, name)
        con.execute("DELETE FROM kb WHERE name = ?", (name,))
        return versions, jobs, own
    versions, jobs, own = await db.run_async(tx)
    await asyncio.to_thread(originals.forget, own)
    root = settings().intake_dir.resolve()
    folder = (root / quote(name, safe="")).resolve()
    if folder.exists() and folder != root and folder.is_relative_to(root):
        await asyncio.to_thread(shutil.rmtree, folder)
    return {"chunks": chunks, "versions": versions, "batch_jobs": jobs}
