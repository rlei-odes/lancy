"""Accounts, logins, sessions and service tokens.

Users log in with their directory account: a bind over LDAPS as the user
(`LDAP_URL`, `LDAP_BIND_TEMPLATE`), then their entry's display name and
direct groups (`memberOf`, no nested groups). An LDAP user's row is created at
the first login, and groups and admin rights (`ADMIN_GROUP`) are taken anew at
every login; a change in the directory takes effect at the next one. Local
accounts, with a password hash in the app database, exist for development
and the eval (`LOCAL_LOGIN`); an admin sets their groups.

A login returns a session token (`ls_…`), sent as a cookie or as a Bearer
header; the pushing side uses a service token per KB (`lk_…`). Only the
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
import ssl
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import ldap3
from ldap3.core.exceptions import LDAPBindError, LDAPException
from ldap3.utils.conv import escape_filter_chars

from lancy import db
from lancy.config import settings

logger = logging.getLogger("lancy.auth")

SESSION_PREFIX = "ls_"
SERVICE_PREFIX = "lk_"

# Characters AD does not allow in a logon name, plus the ones LDAP filters
# and DNs treat specially; a name with any of them never reaches the server.
_BAD_USERNAME = re.compile(r'[\s"/\\\[\]:;|=,+*?<>()&!~\x00]')


@dataclass(frozen=True)
class User:
    id: str
    source: str  # ldap, local
    username: str
    display_name: str
    is_admin: bool
    groups: frozenset[str]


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


# ── LDAP ─────────────────────────────────────────────────────────────────────


def _server() -> ldap3.Server:
    s = settings()
    if not s.ldap_url.startswith("ldaps://"):
        raise ValueError("LDAP_URL must be ldaps://: passwords never cross the network in clear text")
    tls = ldap3.Tls(
        validate=ssl.CERT_REQUIRED,
        version=ssl.PROTOCOL_TLS_CLIENT,
        ca_certs_file=str(s.ldap_ca_file) if s.ldap_ca_file else None,
    )
    return ldap3.Server(s.ldap_url, use_ssl=True, tls=tls, connect_timeout=s.ldap_timeout_s)


def _connection(server: ldap3.Server, user: str, password: str) -> ldap3.Connection:
    """A bound connection; raises LDAPBindError on wrong credentials."""
    return ldap3.Connection(
        server, user=user, password=password, auto_bind=True, receive_timeout=settings().ldap_timeout_s
    )


def ldap_identity(username: str, password: str) -> tuple[str, list[str]] | None:
    """The display name and direct groups (lower case) of a directory user
    whose password is right; None when the bind is refused or the user's
    entry is not found exactly once. Blocking; raises when the directory
    cannot be reached."""
    s = settings()
    if not password:
        return None  # an empty password is an anonymous bind, which LDAP servers accept
    server = _server()
    try:
        conn = _connection(server, s.ldap_bind_template.format(username=username), password)
    except LDAPBindError:
        return None
    search = conn
    try:
        if s.ldap_search_bind_dn:
            search = _connection(server, s.ldap_search_bind_dn, s.ldap_search_bind_password.get_secret_value())
        search.search(
            s.ldap_base_dn,
            f"({s.ldap_user_attribute}={escape_filter_chars(username)})",
            attributes=[s.ldap_display_name_attribute, "memberOf"],
        )
        if len(search.entries) != 1:
            logger.warning("login refused: %d directory entries match the user name", len(search.entries))
            return None
        attrs = search.entries[0].entry_attributes_as_dict
        names = attrs.get(s.ldap_display_name_attribute) or [username]
        groups = [str(g).casefold() for k, v in attrs.items() if k.casefold() == "memberof" for g in v]
        return str(names[0]), groups
    finally:
        if search is not conn:
            search.unbind()
        conn.unbind()


# ── Logins and sessions ──────────────────────────────────────────────────────


def _local_login(con, username: str, password: str) -> str | None:
    row = con.execute(
        "SELECT id, password_hash FROM app_user WHERE source = 'local' AND username = ? AND disabled = 0", (username,)
    ).fetchone()
    if row is None or not verify_password(password, row[1]):
        return None
    return row[0]


def _ldap_user(con, username: str, display_name: str, groups: list[str]) -> str | None:
    """Create or update the LDAP user's row with this login's groups; None
    when an admin disabled the account."""
    admin = settings().admin_group
    is_admin = admin is not None and admin.casefold() in groups
    row = con.execute("SELECT id, disabled FROM app_user WHERE source = 'ldap' AND username = ?", (username,)).fetchone()
    if row is not None and row[1]:
        return None
    if row is None:
        user_id = uuid.uuid4().hex
        con.execute(
            "INSERT INTO app_user (id, source, username, display_name, is_admin, created_at) VALUES (?, 'ldap', ?, ?, ?, ?)",
            (user_id, username, display_name, int(is_admin), _iso(now())),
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
    if user_id is None and s.ldap_url:
        try:
            identity = ldap_identity(name, password)
        except LDAPException as exc:
            logger.error("directory not reachable: %s", type(exc).__name__)
            raise
        if identity is not None:
            user_id = db.run(lambda con: _ldap_user(con, name, *identity))
    if user_id is None:
        return None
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


def create_local_user(username: str, password: str, display_name: str, groups: list[str], is_admin: bool) -> str:
    """Blocking. Raises ValueError for an unusable name or an existing one."""
    name = normalize_username(username)
    if name is None:
        raise ValueError("not a usable user name")
    if len(password) < 12:
        raise ValueError("a local password needs at least 12 characters")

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


def create_service_token(kb: str, label: str) -> tuple[str, str]:
    """Returns the token's ID and the token; the token is shown only here. Blocking."""
    token, token_id = _new_token(SERVICE_PREFIX), uuid.uuid4().hex
    db.run(lambda con: con.execute(
        "INSERT INTO service_token VALUES (?, ?, ?, ?, ?)", (token_id, _token_hash(token), kb, label, _iso(now()))))
    return token_id, token


def service_token_kb(token: str) -> str | None:
    row = db.run(lambda con: con.execute(
        "SELECT kb FROM service_token WHERE token_hash = ?", (_token_hash(token),)).fetchone())
    return row[0] if row else None


def list_service_tokens(kb: str) -> list[dict]:
    rows = db.run(lambda con: con.execute(
        "SELECT id, label, created_at FROM service_token WHERE kb = ? ORDER BY created_at", (kb,)).fetchall())
    return [{"id": r[0], "label": r[1], "created_at": r[2]} for r in rows]


def delete_service_token(kb: str, token_id: str) -> bool:
    return db.run(lambda con: con.execute(
        "DELETE FROM service_token WHERE id = ? AND kb = ?", (token_id, kb)).rowcount) > 0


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
