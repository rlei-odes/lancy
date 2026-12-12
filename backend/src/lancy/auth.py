"""Accounts, logins and sessions.

Users log in with their directory account (`lancy.directory`: a bind over
LDAPS as the user, then their entry's display name and direct groups) or at
an OpenID Connect provider (`lancy.oidc`). A user's row is created at the
first login, and groups and admin rights (the admin group) are taken anew at
every login; a change in the directory takes effect at the next one. Local
accounts, with a password hash in the app database, exist for development
and the eval (`LOCAL_LOGIN`); an admin sets their groups.

A login returns a session token (`ls_…`), sent as a cookie or as a Bearer
header; scripts and systems use API tokens (`lk_…`, `lancy.tokens`). Only the
SHA-256 of a token is stored. Group names are compared in lower case (LDAP
DNs are case-insensitive).

    python -m lancy.auth add-user NAME [--admin] [--group G ...]

creates a local account (the password from LANCY_PASSWORD or a prompt). The
API must be stopped: Turso locks the app database per process.
"""

import argparse
import getpass
import hashlib
import hmac
import logging
import os
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Literal

from ldap3.core.exceptions import LDAPException

from lancy import db, directory, events

if TYPE_CHECKING:
    from lancy.tokens import Token
from lancy.config import settings

logger = logging.getLogger("lancy.auth")

SESSION_PREFIX = "ls_"

# Characters AD does not allow in a logon name, plus the ones LDAP filters
# and DNs treat specially; a name with any of them never reaches the server.
_BAD_USERNAME = re.compile(r'[\s"/\\\[\]:;|=,+*?<>()&!~\x00]')


# Where an account comes from; an API token calls as a user of its own kind.
AccountSource = Literal["ldap", "oidc", "local"]
UserSource = AccountSource | Literal["token"]


@dataclass(frozen=True)
class User:
    """Who calls: a person logged in, or an API token (`token` set), which
    reads only its KBs and is never an admin."""
    id: str
    source: UserSource
    username: str
    display_name: str
    is_admin: bool
    groups: frozenset[str]
    token: "Token | None" = None


def token_user(t: "Token") -> User:
    return User(id=f"token:{t.id}", source="token", username=t.label, display_name=t.label, is_admin=False,
                groups=frozenset(), token=t)


def now() -> datetime:
    return datetime.now(UTC)


def _iso(t: datetime) -> str:
    return t.isoformat(timespec="milliseconds")


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _new_token(prefix: str) -> str:
    return prefix + secrets.token_urlsafe(32)


def normalize_username(username: str) -> str | None:
    """Lower case, or None when the name cannot be a logon name."""
    name = username.strip().casefold()
    if not name or len(name) > 104 or _BAD_USERNAME.search(name):
        return None
    return name


# ── Passwords of local accounts ──────────────────────────────────────────────

_SCRYPT = {"n": 2**14, "r": 8, "p": 1}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    _, n, r, p, salt, digest = stored.split("$")
    candidate = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p))
    return hmac.compare_digest(candidate.hex(), digest)


# ── Logins and sessions ──────────────────────────────────────────────────────


def _local_login(con, username: str, password: str) -> str | None:
    row = con.execute(
        "SELECT id, password_hash FROM app_user WHERE source = 'local' AND username = ? AND disabled = 0", (username,)
    ).fetchone()
    if row is None or not verify_password(password, row[1]):
        return None
    return row[0]


def _directory_user(
    con, source: str, username: str, display_name: str, groups: list[str], admin: str | None
) -> str | None:
    """Create or update the row of a user from the directory or the OIDC
    provider (`source` "ldap" or "oidc") with this login's groups; None when
    an admin disabled the account."""
    is_admin = admin is not None and admin.casefold() in groups
    row = con.execute("SELECT id, disabled FROM app_user WHERE source = ? AND username = ?",
                      (source, username)).fetchone()
    if row is not None and row[1]:
        return None
    if row is None:
        user_id = uuid.uuid4().hex
        con.execute(
            "INSERT INTO app_user (id, source, username, display_name, is_admin, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, source, username, display_name, int(is_admin), _iso(now())),
        )
    else:
        user_id = row[0]
        con.execute("UPDATE app_user SET display_name = ?, is_admin = ? WHERE id = ?", (display_name, int(is_admin), user_id))
    _replace_groups(con, user_id, groups)
    return user_id


def _replace_groups(con, user_id: str, groups: list[str]) -> None:
    con.execute("DELETE FROM user_group WHERE user_id = ?", (user_id,))
    for g in sorted({g.casefold() for g in groups}):
        con.execute("INSERT INTO user_group VALUES (?, ?)", (user_id, g))


def login_wait(username: str, address: str | None) -> float | None:
    """Seconds until this user name, or this address, may try again after too
    many failed logins; None when it may try now. Blocking."""
    s = settings()
    window = timedelta(minutes=s.login_window_minutes)
    by_user, by_address = events.failed_logins(login_name(username), address, window)
    waits = [failures[limit - 1] + window - now()
             for failures, limit in ((by_user, s.login_max_failures), (by_address, s.login_max_failures_per_address))
             if len(failures) >= limit]
    return max(w.total_seconds() for w in waits) if waits else None


def login_name(username: str) -> str:
    """The user name as the event log records it: normalized, or as tried
    (lower case, cut) when it is no usable name."""
    return normalize_username(username) or username.strip().casefold()[:100]


def login(username: str, password: str) -> str | None:
    """A new session token for the user, or None. A local account of that
    name is tried first (with LOCAL_LOGIN), then the directory. Blocking."""
    s = settings()
    name = normalize_username(username)
    if name is None:
        return None
    user_id = None
    if s.local_login:
        user_id = db.run(lambda con: _local_login(con, name, password))
    d = directory.load() if user_id is None else None
    if d is not None and d.method == "ldap" and d.url:
        try:
            identity = directory.identity(name, password, d)
        except LDAPException as exc:
            logger.error("directory not reachable: %s", type(exc).__name__)
            raise
        if identity is not None:
            user_id = db.run(lambda con: _directory_user(con, "ldap", name, *identity, d.admin_group))
    if user_id is None:
        return None
    return _session(user_id)


def oidc_login(username: str, display_name: str, groups: list[str], admin_group: str | None) -> tuple[str, str] | None:
    """A session for a user the OIDC provider has identified, and the user's
    ID; None when an admin disabled the account. Blocking."""
    user_id = db.run(lambda con: _directory_user(con, "oidc", username, display_name, groups, admin_group))
    return None if user_id is None else (_session(user_id), user_id)


def _session(user_id: str) -> str:
    """A new session token for the user. Blocking."""
    s = settings()
    token = _new_token(SESSION_PREFIX)
    t = now()

    def tx(con):
        con.execute("UPDATE app_user SET last_login_at = ? WHERE id = ?", (_iso(t), user_id))
        con.execute("DELETE FROM session WHERE expires_at < ?", (_iso(t),))
        con.execute(
            "INSERT INTO session VALUES (?, ?, ?, ?)",
            (_token_hash(token), user_id, _iso(t), _iso(t + timedelta(hours=s.session_hours))),
        )
    db.run(tx)
    return token


def _user(con, user_id: str) -> User | None:
    row = con.execute(
        "SELECT id, source, username, display_name, is_admin FROM app_user WHERE id = ? AND disabled = 0", (user_id,)
    ).fetchone()
    if row is None:
        return None
    groups = frozenset(r[0] for r in con.execute("SELECT group_name FROM user_group WHERE user_id = ?", (user_id,)))
    return User(row[0], row[1], row[2], row[3], bool(row[4]), groups)


def session_user(token: str) -> User | None:
    """The user of an unexpired session token. Blocking."""
    def tx(con):
        row = con.execute(
            "SELECT user_id FROM session WHERE token_hash = ? AND expires_at > ?", (_token_hash(token), _iso(now()))
        ).fetchone()
        return _user(con, row[0]) if row else None
    return db.run(tx)


def logout(token: str) -> None:
    db.run(lambda con: con.execute("DELETE FROM session WHERE token_hash = ?", (_token_hash(token),)))


# ── Local accounts and users (admin) ─────────────────────────────────────────


def _check_password(password: str) -> None:
    if len(password) < 12:
        raise ValueError("a local password needs at least 12 characters")


def set_local_password(user_id: str, password: str) -> str | None:
    """Set a local account's password (an admin's reset); its sessions end.
    Returns the account's user name, or None when there is no such local
    account (directory users' passwords are the directory's). Raises
    ValueError for a password too short. Blocking."""
    _check_password(password)

    def tx(con):
        row = con.execute("SELECT username FROM app_user WHERE id = ? AND source = 'local'", (user_id,)).fetchone()
        if row is None:
            return None
        con.execute("UPDATE app_user SET password_hash = ? WHERE id = ?", (hash_password(password), user_id))
        con.execute("DELETE FROM session WHERE user_id = ?", (user_id,))
        return row[0]
    return db.run(tx)


def create_local_user(username: str, password: str, display_name: str, groups: list[str], is_admin: bool) -> str:
    """Blocking. Raises ValueError for an unusable name or an existing one."""
    name = normalize_username(username)
    if name is None:
        raise ValueError("not a usable user name")
    _check_password(password)

    def tx(con):
        if con.execute("SELECT 1 FROM app_user WHERE source = 'local' AND username = ?", (name,)).fetchone():
            raise ValueError("a local account of this name exists")
        user_id = uuid.uuid4().hex
        con.execute(
            "INSERT INTO app_user (id, source, username, display_name, password_hash, is_admin, created_at)"
            " VALUES (?, 'local', ?, ?, ?, ?, ?)",
            (user_id, name, display_name or name, hash_password(password), int(is_admin), _iso(now())),
        )
        _replace_groups(con, user_id, groups)
        return user_id
    return db.run(tx)


def set_local_groups(user_id: str, groups: list[str]) -> bool:
    """Replace a local account's groups; False when there is no such local
    account (LDAP users' groups come from the directory). Blocking."""
    def tx(con):
        if not con.execute("SELECT 1 FROM app_user WHERE id = ? AND source = 'local'", (user_id,)).fetchone():
            return False
        _replace_groups(con, user_id, groups)
        return True
    return db.run(tx)


def set_disabled(user_id: str, disabled: bool) -> bool:
    """Disable an account (its sessions end) or enable it again. Blocking."""
    def tx(con):
        n = con.execute("UPDATE app_user SET disabled = ? WHERE id = ?", (int(disabled), user_id)).rowcount
        if disabled:
            con.execute("DELETE FROM session WHERE user_id = ?", (user_id,))
        return n > 0
    return db.run(tx)


def list_users() -> list[dict]:
    def tx(con):
        rows = con.execute(
            "SELECT id, source, username, display_name, is_admin, disabled, created_at, last_login_at"
            " FROM app_user ORDER BY username"
        ).fetchall()
        groups: dict[str, list[str]] = {}
        for user_id, g in con.execute("SELECT user_id, group_name FROM user_group ORDER BY group_name"):
            groups.setdefault(user_id, []).append(g)
        return rows, groups
    rows, groups = db.run(tx)
    keys = ["id", "source", "username", "display_name", "is_admin", "disabled", "created_at", "last_login_at"]
    users = [dict(zip(keys, r)) for r in rows]
    for u in users:
        u["is_admin"], u["disabled"] = bool(u["is_admin"]), bool(u["disabled"])
        u["groups"] = groups.get(u["id"], [])
    return users


# ── Service tokens (the pushing side, one KB each) ───────────────────────────


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add-user", help="create a local account (API stopped)")
    add.add_argument("username")
    add.add_argument("--display-name", default="")
    add.add_argument("--admin", action="store_true")
    add.add_argument("--group", action="append", default=[])
    args = parser.parse_args()
    password = os.environ.get("LANCY_PASSWORD") or getpass.getpass("Password: ")
    db.run(db._init)
    user_id = create_local_user(args.username, password, args.display_name, args.group, args.admin)
    print(user_id)


if __name__ == "__main__":
    main()
