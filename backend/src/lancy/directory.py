"""How users log in: the method and its settings, and the LDAP directory.

Two methods. `ldap`: users bind over LDAPS as themselves (`bind_template`,
`{username}` replaced); their entry gives the display name and direct groups
(`memberOf`, no nested groups). `oidc`: an OpenID Connect provider such as
Keycloak or Entra ID (`lancy.oidc`). Local accounts exist besides either, for
development and the eval (LOCAL_LOGIN).

The settings come from the environment (`LOGIN_METHOD`, `LDAP_*`, `OIDC_*`,
`ADMIN_GROUP`, `PUBLIC_URL`) and are overlaid by those an admin saved on the
setup page (`app_setting` key "directory"), so a deployment can be configured
either way. Secrets are never saved: the LDAP lookup account's password stays
in `LDAP_SEARCH_BIND_PASSWORD`, the OIDC client secret in `OIDC_CLIENT_SECRET`.

`check` tries the LDAP settings an admin is about to save without any user
(connection, lookup account, base DN, admin group); `test_login` tries a
login with a test user, so the bind name and the groups are proven before
anyone is locked out.
"""

import json
import logging
import re
import ssl
from dataclasses import asdict, dataclass, fields
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

import ldap3
from ldap3.core.exceptions import LDAPBindError, LDAPException
from ldap3.utils.conv import escape_filter_chars

from lancy import db
from lancy.config import settings

logger = logging.getLogger("lancy.directory")

_KEY = "directory"


@dataclass
class Directory:
    method: str = "ldap"  # ldap, oidc
    # Each method keeps its own fields, so switching keeps the other's. The
    # admin group: its members administer Lancy. The CA certificate: of the
    # directory's or provider's TLS certificate; the system's CAs without it.
    # LDAP
    admin_group: str | None = None  # the group's DN, as memberOf names it
    ca_pem: str | None = None
    url: str | None = None  # ldaps://host:636
    bind_template: str = "{username}"  # "{username}@corp.example" (AD) or a DN with {username}
    base_dn: str = ""
    user_attribute: str = "sAMAccountName"
    display_name_attribute: str = "displayName"  # "cn" on lldap
    search_bind_dn: str | None = None  # optional lookup account; its password from the environment
    timeout_s: int = 10  # whole seconds: ldap3 packs it into a socket option
    # OIDC
    oidc_issuer: str | None = None  # https://idp.corp.example/realms/corp
    oidc_client_id: str = ""
    oidc_scopes: str = "openid profile email"
    oidc_username_claim: str = "preferred_username"
    oidc_display_name_claim: str = "name"
    oidc_groups_claim: str = "groups"
    oidc_admin_group: str | None = None  # as the groups claim names it, e.g. /lancy-admins
    oidc_ca_pem: str | None = None
    public_url: str | None = None  # Lancy's address as users open it

    def problems(self) -> dict[str, str]:
        """What keeps these settings from working, by field, before any
        connection; only the chosen method's fields count."""
        match self.method:
            case "ldap":
                out = self._ldap_problems()
            case "oidc":
                out = self._oidc_problems()
            case _:
                out = {"method": "ldap or oidc"}
        if not 1 <= self.timeout_s <= 120:
            out["timeout_s"] = "1 to 120 seconds"
        return out

    def _ldap_problems(self) -> dict[str, str]:
        out: dict[str, str] = {}
        if not self.url or not re.fullmatch(r"ldaps://[^\s/:]+(:\d{1,5})?/?", self.url):
            out["url"] = "ldaps://host or ldaps://host:port: passwords never cross the network in clear text"
        if "{username}" not in self.bind_template:
            out["bind_template"] = "must contain {username}"
        if not _DN.fullmatch(self.base_dn):
            out["base_dn"] = "a DN such as dc=corp,dc=example"
        if not self.user_attribute.strip():
            out["user_attribute"] = "empty"
        if not self.display_name_attribute.strip():
            out["display_name_attribute"] = "empty"
        if self.search_bind_dn and not _DN.fullmatch(self.search_bind_dn):
            out["search_bind_dn"] = "a DN such as cn=lancy,ou=service,dc=corp,dc=example"
        elif self.search_bind_dn and settings().ldap_search_bind_password is None:
            out["search_bind_dn"] = "set, but LDAP_SEARCH_BIND_PASSWORD is not"
        if self.admin_group and not _DN.fullmatch(self.admin_group):
            out["admin_group"] = "the group's DN, as memberOf names it"
        if self.ca_pem and "-----BEGIN CERTIFICATE-----" not in self.ca_pem:
            out["ca_pem"] = "a PEM certificate (-----BEGIN CERTIFICATE-----)"
        return out

    def _oidc_problems(self) -> dict[str, str]:
        out: dict[str, str] = {}
        if not self.oidc_issuer or not re.fullmatch(r"https://[^\s/]+(/\S*)?", self.oidc_issuer):
            out["oidc_issuer"] = "https://… : the provider's address, as its discovery document names it"
        if not self.oidc_client_id.strip():
            out["oidc_client_id"] = "empty"
        elif settings().oidc_client_secret is None:
            out["oidc_client_id"] = "set, but OIDC_CLIENT_SECRET is not"
        if "openid" not in self.oidc_scopes.split():
            out["oidc_scopes"] = "must include openid"
        for name in ("oidc_username_claim", "oidc_display_name_claim", "oidc_groups_claim"):
            if not getattr(self, name).strip():
                out[name] = "empty"
        if not self.public_url or not re.fullmatch(r"(https://[^\s/]+|http://localhost(:\d+)?)/?", self.public_url):
            out["public_url"] = "https://… (http://localhost only in development), without a path"
        if self.oidc_ca_pem and "-----BEGIN CERTIFICATE-----" not in self.oidc_ca_pem:
            out["oidc_ca_pem"] = "a PEM certificate (-----BEGIN CERTIFICATE-----)"
        return out

    def bind_name(self, username: str) -> str:
        """The name a user binds as: the template with `{username}` replaced.
        Not `str.format`, which fails on any other brace in the template."""
        return self.bind_template.replace("{username}", username)

    def redirect_uri(self) -> str:
        """Where the OIDC provider sends users back to; registered there."""
        return f"{(self.public_url or '').rstrip('/')}/api/v1/auth/oidc/callback"


# A distinguished name: attribute=value pairs, comma separated.
_DN = re.compile(r"[A-Za-z][\w-]*=[^,=]+(,\s*[A-Za-z][\w-]*=[^,=]+)*")


@lru_cache
def _pem(path: Path | None) -> str | None:
    """A CA file's certificate, read once, like the rest of the environment's settings."""
    return path.read_text() if path else None


def from_environment() -> Directory:
    s = settings()
    return Directory(
        method=s.login_method,
        oidc_issuer=s.oidc_issuer,
        oidc_client_id=s.oidc_client_id,
        oidc_scopes=s.oidc_scopes,
        oidc_username_claim=s.oidc_username_claim,
        oidc_display_name_claim=s.oidc_display_name_claim,
        oidc_groups_claim=s.oidc_groups_claim,
        oidc_admin_group=s.oidc_admin_group,
        oidc_ca_pem=_pem(s.oidc_ca_file),
        public_url=s.public_url,
        url=s.ldap_url,
        bind_template=s.ldap_bind_template,
        base_dn=s.ldap_base_dn,
        user_attribute=s.ldap_user_attribute,
        display_name_attribute=s.ldap_display_name_attribute,
        search_bind_dn=s.ldap_search_bind_dn,
        ca_pem=_pem(s.ldap_ca_file),
        admin_group=s.admin_group,
        timeout_s=s.ldap_timeout_s,
    )


def load() -> Directory:
    """The environment's settings, overlaid by the saved ones. Blocking."""
    d = from_environment()
    row = db.run(lambda con: con.execute("SELECT value FROM app_setting WHERE key = ?", (_KEY,)).fetchone())
    if row:
        saved = json.loads(row[0])
        for f in fields(Directory):
            if f.name in saved:
                setattr(d, f.name, saved[f.name])
    return d


def save(d: Directory) -> None:
    """Save the settings; they apply from the next login. Blocking."""
    value = json.dumps(asdict(d), ensure_ascii=False)
    db.run(lambda con: con.execute(
        "INSERT INTO app_setting VALUES (?, ?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value,"
        " updated_at = excluded.updated_at",
        (_KEY, value, datetime.now(UTC).isoformat(timespec="milliseconds"))))


def describe(problems: dict[str, str]) -> str:
    return "; ".join(f"{field}: {message}" for field, message in problems.items())


def _server(d: Directory) -> ldap3.Server:
    if problems := d.problems():
        raise ValueError(describe(problems))
    tls = ldap3.Tls(validate=ssl.CERT_REQUIRED, version=ssl.PROTOCOL_TLS_CLIENT, ca_certs_data=d.ca_pem or None)
    return ldap3.Server(d.url, use_ssl=True, tls=tls, connect_timeout=d.timeout_s)


def _connection(server: ldap3.Server, user: str, password: str, d: Directory) -> ldap3.Connection:
    """A bound connection; raises LDAPBindError on wrong credentials."""
    return ldap3.Connection(server, user=user, password=password, auto_bind=True, receive_timeout=d.timeout_s)


def _probe(server: ldap3.Server, d: Directory) -> None:
    """Open a connection without binding: reaches the server and checks its
    certificate. Raises LDAPException."""
    probe = ldap3.Connection(server, receive_timeout=d.timeout_s)
    probe.open()
    probe.unbind()


def _search_connection(server: ldap3.Server, conn: ldap3.Connection, d: Directory) -> ldap3.Connection:
    if not d.search_bind_dn:
        return conn
    return _connection(server, d.search_bind_dn, settings().ldap_search_bind_password.get_secret_value(), d)


def _entry(search: ldap3.Connection, username: str, d: Directory) -> list:
    search.search(
        d.base_dn,
        f"({d.user_attribute}={escape_filter_chars(username)})",
        attributes=[d.display_name_attribute, "memberOf"],
    )
    return search.entries


def _identity(entry, username: str, d: Directory) -> tuple[str, list[str]]:
    attrs = entry.entry_attributes_as_dict
    names = attrs.get(d.display_name_attribute) or [username]
    groups = [str(g).casefold() for k, v in attrs.items() if k.casefold() == "memberof" for g in v]
    return str(names[0]), groups


def identity(username: str, password: str, d: Directory) -> tuple[str, list[str]] | None:
    """The display name and direct groups (lower case) of a directory user
    whose password is right; None when the bind is refused or the user's
    entry is not found exactly once. Blocking; raises when the directory
    cannot be reached."""
    if not password:
        return None  # an empty password is an anonymous bind, which LDAP servers accept
    server = _server(d)
    try:
        conn = _connection(server, d.bind_name(username), password, d)
    except LDAPBindError:
        logger.warning("login refused: the directory refused the bind as %s", d.bind_name(username))
        return None
    search = conn
    try:
        search = _search_connection(server, conn, d)
        entries = _entry(search, username, d)
        if len(entries) != 1:
            logger.warning("login refused: %d directory entries match (%s=%s) under %s",
                           len(entries), d.user_attribute, username, d.base_dn)
            return None
        return _identity(entries[0], username, d)
    finally:
        if search is not conn:
            search.unbind()
        conn.unbind()


# Entries that are groups, in AD (group) and in LDAP directories such as
# lldap and OpenLDAP (groupOfNames, groupOfUniqueNames).
_GROUP_FILTER = "(|(objectClass=group)(objectClass=groupOfNames)(objectClass=groupOfUniqueNames))"
_MAX_GROUPS = 2000


def groups(d: Directory) -> list[str]:
    """The DNs (lower case) of the groups under the base DN, as `memberOf`
    names them, read with the lookup account. Blocking; raises without a
    lookup account or when the directory cannot be reached."""
    if not d.search_bind_dn:
        raise ValueError("no lookup account")
    server = _server(d)
    conn = _connection(server, d.search_bind_dn, settings().ldap_search_bind_password.get_secret_value(), d)
    try:
        conn.search(d.base_dn, _GROUP_FILTER, attributes=[], size_limit=_MAX_GROUPS)
        return sorted({e.entry_dn.casefold() for e in conn.entries})
    finally:
        conn.unbind()


class Steps:
    """A test's steps: {step, ok, detail, optional}; ok None for a step not
    run. An optional step checks something the login works without."""

    def __init__(self, names: list[str], optional: frozenset[str] = frozenset()):
        self.names, self.optional, self.steps = names, optional, []

    def add(self, ok: bool | None, detail: str) -> None:
        name = self.names[len(self.steps)]
        self.steps.append({"step": name, "ok": ok, "detail": detail, "optional": name in self.optional})

    def ok(self, detail: str) -> None:
        self.add(True, detail)

    def skip(self, detail: str) -> None:
        self.add(None, detail)

    def fail(self, detail: str) -> list[dict]:
        """The failed step; the later ones listed as not run."""
        self.add(False, detail)
        while len(self.steps) < len(self.names):
            self.add(None, "not run")
        return self.steps


def check(d: Directory) -> list[dict]:
    """The LDAP settings tried without any user: the connection and its
    certificate, then, with a lookup account, its bind, the base DN and the
    admin group. Stops at the first failure. Blocking."""
    t = Steps(["settings", "connection", "lookup account", "base DN", "admin group"],
              frozenset({"lookup account", "base DN", "admin group"}))
    if problems := d.problems():
        return t.fail(describe(problems))
    t.ok("complete")
    server = _server(d)
    try:
        _probe(server, d)
    except LDAPException as exc:
        return t.fail(f"{type(exc).__name__}: {exc}")
    t.ok(f"TLS to {d.url}, certificate verified")
    if not d.search_bind_dn:
        t.skip("none set: users' entries are read with their own bind, which most directories allow")
        t.skip("needs a lookup account; a test login below shows whether users are found")
        t.skip("needs a lookup account; a test login below shows whether the admin group is found")
        return t.steps
    try:
        conn = _connection(server, d.search_bind_dn, settings().ldap_search_bind_password.get_secret_value(), d)
    except LDAPBindError:
        return t.fail(f"bind as {d.search_bind_dn} refused: wrong DN or LDAP_SEARCH_BIND_PASSWORD")
    except LDAPException as exc:
        return t.fail(f"{type(exc).__name__}: {exc}")
    try:
        t.ok(f"bound as {d.search_bind_dn}")
        try:
            conn.search(d.base_dn, "(objectClass=*)", search_scope=ldap3.BASE, attributes=[])
        except LDAPException as exc:
            return t.fail(f"{type(exc).__name__}: {exc}")
        if not conn.entries:
            return t.fail(f"{d.base_dn} not found, or the lookup account may not read it: users would not be found")
        t.ok(f"{d.base_dn} found: users' entries are searched under it")
        if not d.admin_group:
            t.skip("none set: only local accounts administer Lancy")
            return t.steps
        try:
            conn.search(d.admin_group, "(objectClass=*)", search_scope=ldap3.BASE, attributes=[])
        except LDAPException as exc:
            return t.fail(f"{d.admin_group} not found ({type(exc).__name__})")
        if not conn.entries:
            return t.fail(f"{d.admin_group} not found")
        t.ok(f"{d.admin_group} found: its members administer Lancy")
        return t.steps
    finally:
        conn.unbind()


def test_login(d: Directory, username: str, password: str) -> list[dict]:
    """A login with these settings, step by step: the bind as the user (which
    proves the bind name template), the user's entry, its groups, admin group
    membership. Stops at the first failure; never reports a password.
    Blocking."""
    t = Steps(["bind", "entry", "groups", "admin group"], frozenset({"admin group"}))
    if problems := d.problems():
        return t.fail(describe(problems))
    if not password:
        return t.fail("the test user's password is empty")
    server = _server(d)
    bind_name = d.bind_name(username)
    try:
        conn = _connection(server, bind_name, password, d)
    except LDAPBindError:
        return t.fail(f"bind as {bind_name} refused: wrong name template, user name or password")
    except LDAPException as exc:
        return t.fail(f"{type(exc).__name__}: {exc}")
    t.ok(f"bound as {bind_name}")
    search = conn
    try:
        try:
            search = _search_connection(server, conn, d)
            entries = _entry(search, username, d)
        except LDAPException as exc:
            return t.fail(f"{type(exc).__name__}: {exc}")
        if len(entries) != 1:
            return t.fail(f"{len(entries)} entries with {d.user_attribute}={username} under {d.base_dn}; one is needed")
        display_name, groups = _identity(entries[0], username, d)
        t.ok(f"{entries[0].entry_dn} ({display_name})")
        if not groups:
            return t.fail("the entry has no memberOf groups; without groups the user reads no KB")
        t.ok(f"{len(groups)} groups: {', '.join(groups[:5])}{', …' if len(groups) > 5 else ''}")
        if d.admin_group:
            member = d.admin_group.casefold() in groups
            t.add(member, "the test user is in it" if member else "the test user is not in it")
        else:
            t.skip("none set: only local accounts administer Lancy")
        return t.steps
    finally:
        if search is not conn:
            search.unbind()
        conn.unbind()
