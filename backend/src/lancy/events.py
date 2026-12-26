"""The event log: what happened to logins, ingestion and retention, for admins to read.

One row per event, of one `kind`:

- `login`: every login attempt, with the user name tried and the client's
  address; outcome `success`, `failed` (wrong name or password), `blocked`
  (refused for too many failures, without asking the directory) or `error`
  (the directory not reachable). The failures are what the login limit
  counts (`lancy.auth.login_wait`).
- `ingest`: what became of a pushed document version; outcome `indexed`
  (chunks, duration, file size), `failed` (the error), `cancelled`,
  `invalid`, `valid` or `deleted`.
- `retention`: a run of the retention policy (`lancy.retention`); outcome
  `success` with the counts removed, or `error`. `user_id` is the admin who
  applied it, empty for an automatic run.
- `admin`: an admin's change that affects everyone or cannot be undone; outcome `kb_deleted`
  (the KB, with what was removed), `documents_deleted` (many at once,
  with the counts), `ingest_stopped`, `ingest_started` or `password_set` (a local account's
  password reset; `subject` the account's user name). `user_id` and
  `username` are the admin's.

`subject` names what the event is about (a document version as
`doc_id/revision/version`), `detail` holds the rest as JSON. Never a
password, a token or document text. The table is defined in `lancy.db`.
"""

import json
from datetime import UTC, datetime, timedelta
from typing import Literal, get_args

from lancy import db

# What the log records; the admin route filters by the same type.
# `original`: a document's original that could not be fetched from its KB's
# document source (lancy.originals), with why as the outcome.
Kind = Literal["login", "ingest", "retention", "admin", "original"]
KINDS: list[str] = list(get_args(Kind))

_COLUMNS = ["id", "created_at", "kind", "outcome", "user_id", "username", "address", "kb", "subject", "detail"]


def now() -> datetime:
    return datetime.now(UTC)


def _iso(t: datetime) -> str:
    return t.isoformat(timespec="milliseconds")


def record(
    kind: str, outcome: str, *, user_id: str | None = None, username: str | None = None, address: str | None = None,
    kb: str | None = None, subject: str | None = None, detail: dict | None = None,
) -> None:
    """Append one event. Blocking."""
    if kind not in KINDS:
        raise ValueError(f"unknown event kind {kind!r}")
    row = (_iso(now()), kind, outcome, user_id, username, address, kb, subject,
           json.dumps(detail, ensure_ascii=False) if detail else None)
    db.run(lambda con: con.execute(
        f"INSERT INTO event_log ({', '.join(_COLUMNS[1:])}) VALUES ({', '.join('?' * len(row))})", row))


def failed_logins(username: str, address: str | None, window: timedelta) -> tuple[list[datetime], list[datetime]]:
    """The failed logins in the last `window`, newest first: those for this
    user name since its last successful login, and those from this address.
    Blocking."""
    since = _iso(now() - window)

    def tx(con):
        last_success = con.execute(
            "SELECT MAX(created_at) FROM event_log WHERE kind = 'login' AND outcome = 'success' AND username = ?",
            (username,)).fetchone()[0]
        by_user = con.execute(
            "SELECT created_at FROM event_log WHERE kind = 'login' AND outcome = 'failed' AND username = ?"
            " AND created_at > ? ORDER BY created_at DESC", (username, max(since, last_success or since))).fetchall()
        by_address = [] if address is None else con.execute(
            "SELECT created_at FROM event_log WHERE kind = 'login' AND outcome = 'failed' AND address = ?"
            " AND created_at > ? ORDER BY created_at DESC", (address, since)).fetchall()
        return by_user, by_address

    by_user, by_address = db.run(tx)
    return [datetime.fromisoformat(r[0]) for r in by_user], [datetime.fromisoformat(r[0]) for r in by_address]


def query(
    kind: str | None = None, outcome: str | None = None, kb: str | None = None, days: int | None = None,
    limit: int = 50, offset: int = 0,
) -> dict:
    """A page of events, newest first, with the total that match. Blocking."""
    where, args = [], []
    for column, value in (("kind", kind), ("outcome", outcome), ("kb", kb)):
        if value:
            where.append(f"{column} = ?")
            args.append(value)
    if days:
        where.append("created_at > ?")
        args.append(_iso(now() - timedelta(days=days)))
    clause = f" WHERE {' AND '.join(where)}" if where else ""

    def tx(con):
        total = con.execute(f"SELECT COUNT(*) FROM event_log{clause}", args).fetchone()[0]
        rows = con.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM event_log{clause} ORDER BY id DESC LIMIT ? OFFSET ?",
            [*args, limit, offset]).fetchall()
        return total, rows

    total, rows = db.run(tx)
    events = [dict(zip(_COLUMNS, r)) for r in rows]
    for e in events:
        e["detail"] = json.loads(e["detail"]) if e["detail"] else {}
    return {"events": events, "total": total, "limit": limit, "offset": offset}
