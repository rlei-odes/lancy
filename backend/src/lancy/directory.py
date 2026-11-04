"""The directory users log in against: settings, connection, lookup, test.

Users bind over LDAPS as themselves (`bind_template`, `{username}` replaced);
their entry gives the display name and direct groups (`memberOf`, no nested
groups). The settings come from the environment (`LDAP_*`, `ADMIN_GROUP`)
and are overlaid by those an admin saved on the setup page (`app_setting`
key "directory"), so a deployment can be configured either way. The lookup
account's password is never saved: it stays in `LDAP_SEARCH_BIND_PASSWORD`.

`test` runs the settings an admin is about to save, step by step, with a test
user, so a wrong value shows where it goes wrong before anyone is locked out.
"""

import json
import logging
import ssl
from dataclasses import asdict, dataclass, fields
from datetime import UTC, datetime

import ldap3
from ldap3.core.exceptions import LDAPBindError, LDAPException
from ldap3.utils.conv import escape_filter_chars

from lancy import db
from lancy.config import settings

logger = logging.getLogger("lancy.directory")

_KEY = "directory"


@dataclass
class Directory:
    url: str | None = None  # ldaps://host:636
    bind_template: str = "{username}"  # "{username}@corp.example" (AD) or a DN with {username}
    base_dn: str = ""
    user_attribute: str = "sAMAccountName"
    display_name_attribute: str = "displayName"  # "cn" on lldap
    search_bind_dn: str | None = None  # optional lookup account; its password from the environment
    ca_pem: str | None = None  # CA certificate of the directory's TLS certificate; the system's CAs without it
    admin_group: str | None = None  # its DN, as memberOf names it
    timeout_s: int = 10  # whole seconds: ldap3 packs it into a socket option

    def problems(self) -> list[str]:
        """What keeps these settings from working, before any connection."""
        out = []
        if not self.url or not self.url.startswith("ldaps://"):
            out.append("the URL must start with ldaps://: passwords never cross the network in clear text")
        if "{username}" not in self.bind_template:
            out.append("the bind name template must contain {username}")
        if not self.base_dn:
            out.append("the base DN is empty")
        if self.search_bind_dn and settings().ldap_search_bind_password is None:
            out.append("a lookup account is set, but LDAP_SEARCH_BIND_PASSWORD is not")
        return out


def from_environment() -> Directory:
    s = settings()
    return Directory(
        url=s.ldap_url,
        bind_template=s.ldap_bind_template,
        base_dn=s.ldap_base_dn,
        user_attribute=s.ldap_user_attribute,
        display_name_attribute=s.ldap_display_name_attribute,
        search_bind_dn=s.ldap_search_bind_dn,
        ca_pem=s.ldap_ca_file.read_text() if s.ldap_ca_file else None,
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


def _server(d: Directory) -> ldap3.Server:
    if problems := d.problems():
        raise ValueError("; ".join(problems))
    tls = ldap3.Tls(validate=ssl.CERT_REQUIRED, version=ssl.PROTOCOL_TLS_CLIENT, ca_certs_data=d.ca_pem or None)
    return ldap3.Server(d.url, use_ssl=True, tls=tls, connect_timeout=d.timeout_s)


def _connection(server: ldap3.Server, user: str, password: str, d: Directory) -> ldap3.Connection:
    """A bound connection; raises LDAPBindError on wrong credentials."""
    return ldap3.Connection(server, user=user, password=password, auto_bind=True, receive_timeout=d.timeout_s)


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
        conn = _connection(server, d.bind_template.format(username=username), password, d)
    except LDAPBindError:
        return None
    search = conn
    try:
        search = _search_connection(server, conn, d)
        entries = _entry(search, username, d)
        if len(entries) != 1:
            logger.warning("login refused: %d directory entries match the user name", len(entries))
            return None
        return _identity(entries[0], username, d)
    finally:
        if search is not conn:
            search.unbind()
        conn.unbind()


def test(d: Directory, username: str, password: str) -> list[dict]:
    """Each step of a login with these settings: {step, ok, detail}. Stops at
    the first failure; the later steps are listed as not run. Never reports
    a password. Blocking."""
    names = ["settings", "connection", "bind", "entry", "groups", "admin group"]
    steps: list[dict] = []

    def ok(detail: str) -> None:
        steps.append({"step": names[len(steps)], "ok": True, "detail": detail})

    def fail(detail: str) -> list[dict]:
        steps.append({"step": names[len(steps)], "ok": False, "detail": detail})
        steps.extend({"step": n, "ok": None, "detail": "not run"} for n in names[len(steps):])
        return steps

    if problems := d.problems():
        return fail("; ".join(problems))
    ok("complete")
    server = _server(d)
    try:
        probe = ldap3.Connection(server, receive_timeout=d.timeout_s)
        probe.open()
        probe.unbind()
    except LDAPException as exc:
        return fail(f"{type(exc).__name__}: {exc}")
    ok(f"TLS to {d.url}, certificate verified")
    if not password:
        return fail("the test user's password is empty")
    bind_name = d.bind_template.format(username=username)
    try:
        conn = _connection(server, bind_name, password, d)
    except LDAPBindError:
        return fail(f"bind as {bind_name} refused: wrong name template, user name or password")
    except LDAPException as exc:
        return fail(f"{type(exc).__name__}: {exc}")
    ok(f"bound as {bind_name}")
    search = conn
    try:
        try:
            search = _search_connection(server, conn, d)
            entries = _entry(search, username, d)
        except LDAPException as exc:
            return fail(f"{type(exc).__name__}: {exc}")
        if len(entries) != 1:
            return fail(f"{len(entries)} entries with {d.user_attribute}={username} under {d.base_dn}; one is needed")
        display_name, groups = _identity(entries[0], username, d)
        ok(f"{entries[0].entry_dn} ({display_name})")
        if not groups:
            return fail("the entry has no memberOf groups; without groups the user reads no KB")
        ok(f"{len(groups)} groups: {', '.join(groups[:5])}{', …' if len(groups) > 5 else ''}")
        if d.admin_group:
            member = d.admin_group.casefold() in groups
            steps.append({"step": "admin group", "ok": member,
                          "detail": "the test user is in it" if member else "the test user is not in it"})
        else:
            steps.append({"step": "admin group", "ok": None, "detail": "no admin group set"})
        return steps
    finally:
        if search is not conn:
            search.unbind()
        conn.unbind()
