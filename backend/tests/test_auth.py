"""Accounts, KB access and service tokens (lancy.auth, lancy.kbs, the API's
checks). Offline: a fresh app database, ldap3's mock directory for LDAP, and
no lifespan, so no service is reached; every request here is refused or
answered before retrieval."""

import asyncio

import ldap3
import pytest
from fastapi.testclient import TestClient
from haystack import Document
from ldap3.core.exceptions import LDAPBindError

from lancy import api, auth, clients, directory, events, records, search
from lancy.answer import Answer
from lancy.config import settings

PASSWORD = "correct horse battery"


@pytest.fixture
def client(app_db):
    return TestClient(api.app)


def _login(client, username, password=PASSWORD) -> dict:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    client.cookies.clear()  # the tests send the token as a Bearer header
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture
def setup(client):
    """An admin, KBs `a` and `b`, and a user of group `qm` that may read `a` only."""
    auth.create_local_user("admin", PASSWORD, "Admin", [], is_admin=True)
    admin = _login(client, "admin")
    for kb in ("a", "b"):
        assert client.put(f"/api/v1/admin/kbs/{kb}", json={"title": kb.upper()}, headers=admin).status_code == 200
    client.put("/api/v1/admin/kbs/a/groups", json={"groups": ["QM"]}, headers=admin)
    client.put("/api/v1/admin/kbs/b/groups", json={"groups": ["hr"]}, headers=admin)
    r = client.post("/api/v1/admin/users", json={"username": "Anna", "password": PASSWORD, "groups": ["qm"]},
                    headers=admin)
    assert r.status_code == 201
    return admin, _login(client, "anna")


def test_password_hash():
    stored = auth.hash_password(PASSWORD)
    assert stored.startswith("scrypt$") and PASSWORD not in stored
    assert auth.verify_password(PASSWORD, stored)
    assert not auth.verify_password(PASSWORD + "x", stored)


@pytest.mark.parametrize("name", ["*", "anna)(uid=*", "a,b", "a b", "", "x" * 105, "anna\x00"])
def test_usernames_that_could_rewrite_a_filter_or_dn_are_refused(name):
    assert auth.normalize_username(name) is None


def test_login_me_and_logout(client, setup):
    _, anna = setup
    me = client.get("/api/v1/auth/me", headers=anna).json()
    assert (me["username"], me["groups"], me["is_admin"]) == ("anna", ["qm"], False)
    assert me["kbs"] == [{"name": "a", "title": "A", "default_filters": {}}]
    assert client.post("/api/v1/auth/login", json={"username": "anna", "password": "wrong"}).status_code == 401
    assert client.get("/api/v1/auth/me").status_code == 401
    client.post("/api/v1/auth/logout", headers=anna)
    assert client.get("/api/v1/auth/me", headers=anna).status_code == 401


def test_cookie_session(client, setup):
    client.cookies.clear()
    client.post("/api/v1/auth/login", json={"username": "anna", "password": PASSWORD})
    assert client.get("/api/v1/auth/me").json()["username"] == "anna"


def test_kb_access(client, setup):
    admin, anna = setup
    assert client.get("/api/v1/kbs", headers=anna).json() == [{"name": "a", "title": "A", "default_filters": {}}]
    # A KB the user may not read looks like one that does not exist.
    for kb in ("b", "nonexistent"):
        assert client.post("/api/v1/retrieve", json={"query": "x", "kb": kb}, headers=anna).status_code == 404
        assert client.post("/api/v1/answer", json={"question": "x", "kb": kb}, headers=anna).status_code == 404
        assert client.get(f"/api/v1/kbs/{kb}/stats", headers=anna).status_code == 404
    assert client.post("/api/v1/retrieve", json={"query": "x", "kb": "a"}).status_code == 401
    # Being an admin does not grant reading.
    assert client.get("/api/v1/kbs", headers=admin).json() == []
    assert client.post("/api/v1/retrieve", json={"query": "x", "kb": "a"}, headers=admin).status_code == 404


def test_admin_endpoints_need_an_admin(client, setup):
    _, anna = setup
    assert client.get("/api/v1/admin/kbs", headers=anna).status_code == 403
    assert client.post("/api/v1/admin/users", json={"username": "x", "password": PASSWORD}, headers=anna).status_code == 403
    assert client.get("/api/v1/admin/users").status_code == 401


def test_group_change_and_disable(client, setup):
    admin, anna = setup
    users = {u["username"]: u for u in client.get("/api/v1/admin/users", headers=admin).json()}
    anna_id = users["anna"]["id"]
    client.put(f"/api/v1/admin/users/{anna_id}/groups", json={"groups": ["hr"]}, headers=admin)
    assert [kb["name"] for kb in client.get("/api/v1/kbs", headers=anna).json()] == ["b"]
    client.patch(f"/api/v1/admin/users/{anna_id}", json={"disabled": True}, headers=admin)
    assert client.get("/api/v1/auth/me", headers=anna).status_code == 401
    assert client.post("/api/v1/auth/login", json={"username": "anna", "password": PASSWORD}).status_code == 401


def _token(client, admin, **grant) -> dict:
    r = client.post("/api/v1/admin/tokens", json={"label": "script", **grant}, headers=admin)
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_an_api_token_reaches_its_kbs_with_its_scopes(client, setup):
    admin, anna = setup
    dms = _token(client, admin, kbs=["a"], scopes=["documents:read", "documents:write"])
    assert client.get("/api/v1/kbs/a/documents", headers=dms).json() == []
    # Another KB looks like one that does not exist.
    assert client.get("/api/v1/kbs/b/documents", headers=dms).status_code == 404
    push = {"files": {"file": ("x.pdf", b"%PDF")}, "data": {"metadata": "{}"}}
    assert client.put("/api/v1/kbs/b/documents/D/revisions/A/versions/1", headers=dms, **push).status_code == 404
    assert [kb["name"] for kb in client.get("/api/v1/kbs", headers=dms).json()] == ["a"]
    # Without the scope, the endpoint refuses; a token is no session, and no admin.
    r = client.post("/api/v1/retrieve", json={"query": "q", "kb": "a"}, headers=dms)
    assert r.status_code == 403 and "search" in r.json()["detail"]
    assert client.get("/api/v1/auth/me", headers=dms).status_code == 401
    assert client.get("/api/v1/conversations", headers=dms).status_code == 401
    assert client.get("/api/v1/admin/tokens", headers=dms).status_code == 401
    # A reading token may not write.
    reader = _token(client, admin, kbs=["a"], scopes=["documents:read"])
    assert client.put("/api/v1/kbs/a/documents/D/revisions/A/versions/1", headers=reader, **push).status_code == 403
    # Sessions: an admin reaches the intake, a user does not.
    assert client.get("/api/v1/kbs/a/documents", headers=anna).status_code == 403
    assert client.get("/api/v1/kbs/a/documents", headers={"Authorization": "Bearer lk_wrong"}).status_code == 401
    # Revoked.
    listed = client.get("/api/v1/admin/tokens", headers=admin).json()
    assert {t["label"] for t in listed} == {"script"} and all("token" not in t for t in listed)
    for t in listed:
        client.delete(f"/api/v1/admin/tokens/{t['id']}", headers=admin)
    assert client.get("/api/v1/kbs/a/documents", headers=dms).status_code == 401


def test_a_token_for_all_kbs_reaches_kbs_created_later(client, setup):
    admin, _ = setup
    every = _token(client, admin, all_kbs=True, scopes=["documents:read"])
    assert [kb["name"] for kb in client.get("/api/v1/kbs", headers=every).json()] == ["a", "b"]
    client.put("/api/v1/admin/kbs/c", json={"title": "C"}, headers=admin)
    assert client.get("/api/v1/kbs/c/documents", headers=every).json() == []
    # A grant must name KBs and scopes that exist.
    bad = [{"kbs": ["nope"], "scopes": ["search"]}, {"kbs": ["a"], "scopes": ["fly"]}, {"kbs": [], "scopes": ["search"]},
           {"all_kbs": True, "scopes": []}]
    for grant in bad:
        assert client.post("/api/v1/admin/tokens", json={"label": "x", **grant}, headers=admin).status_code == 422


def test_service_tokens_from_before_become_api_tokens(app_db):
    from lancy import db, tokens

    def old(con):
        con.execute("CREATE TABLE service_token (id TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE,"
                    " kb TEXT NOT NULL, label TEXT NOT NULL, created_at TEXT NOT NULL)")
        con.execute("INSERT INTO service_token VALUES ('t1', ?, 'a', 'DMS', '2026-11-01T00:00:00.000+00:00')",
                    (auth._token_hash("lk_old"),))
    db.run(old)
    asyncio.run(db.init())
    t = tokens.lookup("lk_old")
    assert (t.label, t.all_kbs, t.kbs, t.scopes) == ("DMS", False, {"a"}, {"documents:read", "documents:write"})


def test_answer_records_carry_the_user_and_stay_theirs(client, setup):
    admin, anna = setup
    anna_id = client.get("/api/v1/auth/me", headers=anna).json()["id"]
    result = Answer(status="answered", language="de", claims=[], missing="",
                    sources={"S1": Document(id="c1", content="t", meta={"doc": "d"})})
    record_id = asyncio.run(records.write(anna_id, "a", "Frage?", result, "m", "p", {}, {}, []))
    assert client.get(f"/api/v1/answers/{record_id}", headers=anna).json()["user_id"] == anna_id
    assert client.get(f"/api/v1/answers/{record_id}", headers=admin).status_code == 200
    client.post("/api/v1/admin/users", json={"username": "ben", "password": PASSWORD, "groups": ["qm"]}, headers=admin)
    assert client.get(f"/api/v1/answers/{record_id}", headers=_login(client, "ben")).status_code == 404


# ── LDAP, against ldap3's mock directory ─────────────────────────────────────


@pytest.fixture
def mock_directory(app_db, monkeypatch):
    monkeypatch.setenv("LDAP_URL", "ldaps://dc.test:636")
    monkeypatch.setenv("LDAP_BIND_TEMPLATE", "uid={username},ou=people,dc=test")
    monkeypatch.setenv("LDAP_BASE_DN", "dc=test")
    monkeypatch.setenv("LDAP_USER_ATTRIBUTE", "uid")
    monkeypatch.setenv("ADMIN_GROUP", "CN=Lancy-Admins,OU=Groups,DC=test")
    monkeypatch.setenv("LOCAL_LOGIN", "false")
    settings.cache_clear()
    server = ldap3.Server("mock")
    dit = ldap3.Connection(server, client_strategy=ldap3.MOCK_SYNC).strategy

    def connection(server_, user, password, d):
        conn = ldap3.Connection(server, user=user, password=password, client_strategy=ldap3.MOCK_SYNC)
        if not conn.bind():
            raise LDAPBindError("invalid credentials")
        return conn

    monkeypatch.setattr(directory, "_server", lambda d: server)
    monkeypatch.setattr(directory, "_connection", connection)
    return dit


def _person(dit, uid, groups):
    dn = f"uid={uid},ou=people,dc=test"
    dit.add_entry(dn, {"uid": uid, "userPassword": PASSWORD, "displayName": uid.title(), "memberOf": groups,
                       "objectClass": "person"})
    return dn


def test_ldap_login_takes_direct_groups_and_admin_rights(mock_directory):
    _person(mock_directory, "carla", ["CN=QM,OU=Groups,DC=test", "CN=Lancy-Admins,OU=Groups,DC=test"])
    token = auth.login("Carla", PASSWORD)
    user = auth.session_user(token)
    assert (user.source, user.username, user.display_name, user.is_admin) == ("ldap", "carla", "Carla", True)
    assert user.groups == {"cn=qm,ou=groups,dc=test", "cn=lancy-admins,ou=groups,dc=test"}
    assert auth.login("carla", "wrong") is None
    assert auth.login("carla", "") is None  # never an anonymous bind
    assert auth.login("nobody", PASSWORD) is None


def test_ldap_groups_change_at_the_next_login(mock_directory):
    dn = _person(mock_directory, "dora", ["CN=QM,OU=Groups,DC=test"])
    first = auth.session_user(auth.login("dora", PASSWORD))
    mock_directory.remove_entry(dn)
    _person(mock_directory, "dora", ["CN=HR,OU=Groups,DC=test"])
    assert first.groups == {"cn=qm,ou=groups,dc=test"}
    second = auth.session_user(auth.login("dora", PASSWORD))
    assert second.id == first.id and second.groups == {"cn=hr,ou=groups,dc=test"}


def test_directory_settings_are_checked_before_connecting():
    d = directory.Directory(url="ldap://dc.test:389", bind_template="uid=x", base_dn="")
    assert len(d.problems()) == 3
    with pytest.raises(ValueError, match="ldaps"):
        directory._server(d)


def test_the_bind_name_replaces_only_the_user_name():
    # Any other brace in the template stays as written (str.format raised KeyError).
    d = directory.Directory(bind_template="cn={username},ou={team},dc=corp")
    assert d.bind_name("anna") == "cn=anna,ou={team},dc=corp"


# ── The KB filter inside the query ───────────────────────────────────────────


class _Capture:
    def __init__(self):
        self.body = None

    async def search(self, index, body, params):
        self.body, self.params = body, params
        return {"hits": {"hits": []}}


def test_kb_filter_is_in_both_sub_queries():
    os_client = _Capture()
    retriever = search.HybridRetriever(os_client, "i", "lancy-minmax")
    asyncio.run(retriever.run_async(query="q", query_embedding=[0.0], kbs=["a"]))
    bm25, knn = os_client.body["query"]["hybrid"]["queries"]
    expected = {"terms": {"kb": ["a"]}}
    assert bm25["bool"]["filter"][0]["bool"]["filter"] == [expected]
    assert knn["knn"]["embedding"]["filter"]["bool"]["filter"] == [expected]
    with pytest.raises(ValueError):
        asyncio.run(retriever.run_async(query="q", query_embedding=[0.0], kbs=[]))


def test_an_explained_search_reads_each_hit_by_sub_query():
    os_client = _Capture()
    retriever = search.HybridRetriever(os_client, "i", "lancy-minmax")
    asyncio.run(retriever.run_async(query="q", query_embedding=[0.0], kbs=["a"], explain=True))
    bm25, knn = os_client.body["query"]["hybrid"]["queries"]
    assert (bm25["bool"]["_name"], knn["knn"]["embedding"]["_name"]) == ("keyword", "vector")
    assert os_client.params == {"search_pipeline": "lancy-minmax-explained", "explain": "true"}
    assert "highlight" in os_client.body
    # One explanation detail per sub-query that found the hit, in query order.
    hit = {"_id": "c", "_score": 0.5, "_source": {"content": "Flash point 23 °C"},
           "matched_queries": ["vector", "keyword"],
           "_explanation": {"value": 0.5, "details": [
               {"value": 0.4, "details": [{"value": 6.5}]}, {"value": 0.6, "details": [{"value": 0.8}]}]},
           "highlight": {"content": ["⟦hit⟧Flash⟦/hit⟧ ⟦hit⟧point⟦/hit⟧ 23 °C"], "content.en": ["⟦hit⟧Flash⟦/hit⟧ point 23 °C"]}}
    d = search._with_details(search._documents({"hits": {"hits": [dict(hit)]}})[0], hit)
    assert d.meta["found_by"] == ["keyword", "vector"]
    assert d.meta["sub_scores"] == {"keyword": {"raw": 6.5, "fused": 0.4}, "vector": {"raw": 0.8, "fused": 0.6}}
    assert d.meta["matched_terms"] == ["Flash", "point"]
    # Found by the vector alone: its one detail is the vector's.
    alone = {**hit, "matched_queries": ["vector"], "_explanation": {"details": [{"value": 1.0, "details": [{"value": 0.8}]}]}}
    alone.pop("highlight")
    d = search._with_details(search._documents({"hits": {"hits": [dict(alone, _source={"content": "x"})]}})[0], alone)
    assert d.meta["sub_scores"] == {"vector": {"raw": 0.8, "fused": 1.0}} and "matched_terms" not in d.meta


# ── Directory settings (the setup page) ──────────────────────────────────────


def test_saved_directory_settings_overlay_the_environment(client, setup, monkeypatch):
    admin, anna = setup
    monkeypatch.setenv("LDAP_BASE_DN", "dc=from-env")
    settings.cache_clear()
    assert client.get("/api/v1/admin/directory", headers=admin).json()["base_dn"] == "dc=from-env"
    assert client.get("/api/v1/admin/directory", headers=anna).status_code == 403
    body = {"url": "ldaps://dc.test:636", "bind_template": "{username}@corp.test", "base_dn": "dc=corp,dc=test",
            "admin_group": "CN=Admins,DC=corp,DC=test"}
    saved = client.put("/api/v1/admin/directory", headers=admin, json=body).json()
    assert (saved["base_dn"], saved["search_bind_password_set"]) == ("dc=corp,dc=test", False)
    assert directory.load().bind_template == "{username}@corp.test"
    # Settings that cannot work are refused, and the saved ones stay.
    r = client.put("/api/v1/admin/directory", headers=admin, json={**body, "url": "ldap://dc.test"})
    assert r.status_code == 422 and "ldaps" in r.json()["detail"]
    assert directory.load().url == "ldaps://dc.test:636"


def test_directory_check_and_test_login_stop_at_the_first_failing_step(client, setup):
    admin, _ = setup
    bad = {"url": "ldap://dc.test", "base_dn": "dc=t"}
    steps = client.post("/api/v1/admin/directory/check", headers=admin, json=bad).json()
    assert steps[0]["step"] == "settings" and steps[0]["ok"] is False and "url:" in steps[0]["detail"]
    assert {s["ok"] for s in steps[1:]} == {None}
    steps = client.post("/api/v1/admin/directory/test", headers=admin, json={
        "settings": bad, "username": "anna", "password": "x"}).json()
    assert steps[0]["step"] == "bind" and steps[0]["ok"] is False


def test_directory_problems_name_their_field():
    d = directory.Directory(url="ldaps://dc.test", bind_template="{username}", base_dn="dc=test",
                            search_bind_dn="not a dn", admin_group="Admins", ca_pem="x")
    assert set(d.problems()) == {"search_bind_dn", "admin_group", "ca_pem"}
    o = directory.Directory(method="oidc", oidc_issuer="http://idp.test", oidc_scopes="profile",
                            public_url="https://lancy.test/app", admin_group="not a dn")
    # The LDAP admin group is not the OIDC method's concern.
    assert set(o.problems()) == {"oidc_issuer", "oidc_client_id", "oidc_scopes", "public_url"}


@pytest.fixture
def lookup(mock_directory, monkeypatch):
    """The mock directory with a lookup account, the base entry and two groups."""
    monkeypatch.setenv("LDAP_SEARCH_BIND_DN", "uid=lookup,ou=service,dc=test")
    monkeypatch.setenv("LDAP_SEARCH_BIND_PASSWORD", "lookup-secret")
    settings.cache_clear()
    monkeypatch.setattr(directory, "_probe", lambda server, d: None)
    mock_directory.add_entry("dc=test", {"objectClass": "domain", "dc": "test"})
    mock_directory.add_entry("uid=lookup,ou=service,dc=test", {"uid": "lookup", "userPassword": "lookup-secret",
                                                               "objectClass": "person"})
    for cn in ("Lancy-Admins", "QM"):
        mock_directory.add_entry(f"cn={cn},ou=groups,dc=test", {"cn": cn, "objectClass": "groupOfNames"})
    return mock_directory


def test_directory_check_without_a_user(lookup, monkeypatch):
    steps = directory.check(directory.load())
    assert [(s["step"], s["ok"]) for s in steps] == [
        ("settings", True), ("connection", True), ("lookup account", True), ("base DN", True), ("admin group", True)]
    # A wrong lookup password stops at its bind.
    monkeypatch.setenv("LDAP_SEARCH_BIND_PASSWORD", "wrong")
    settings.cache_clear()
    steps = directory.check(directory.load())
    assert (steps[2]["step"], steps[2]["ok"]) == ("lookup account", False) and steps[3]["ok"] is None
    # Without a lookup account, only the connection is checked.
    monkeypatch.delenv("LDAP_SEARCH_BIND_DN")
    settings.cache_clear()
    assert [s["ok"] for s in directory.check(directory.load())] == [True, True, None, None, None]


def test_directory_groups_and_a_test_login(lookup):
    assert directory.groups(directory.load()) == ["cn=lancy-admins,ou=groups,dc=test", "cn=qm,ou=groups,dc=test"]
    _person(lookup, "carla", ["CN=QM,OU=Groups,DC=test", "CN=Lancy-Admins,OU=Groups,DC=test"])
    steps = directory.test_login(directory.load(), "carla", PASSWORD)
    assert [(s["step"], s["ok"]) for s in steps] == [("bind", True), ("entry", True), ("groups", True),
                                                     ("admin group", True)]
    assert directory.test_login(directory.load(), "carla", "wrong")[0]["ok"] is False


@pytest.fixture
def limited(client, monkeypatch):
    """Local accounts anna and admin; at most 3 failed logins per user name and
    5 per address within 15 minutes."""
    monkeypatch.setenv("LOGIN_MAX_FAILURES", "3")
    monkeypatch.setenv("LOGIN_MAX_FAILURES_PER_ADDRESS", "5")
    settings.cache_clear()
    auth.create_local_user("anna", PASSWORD, "Anna", [], is_admin=False)
    auth.create_local_user("admin", PASSWORD, "Admin", [], is_admin=True)
    yield client
    settings.cache_clear()


def _try(client, username, password=PASSWORD):
    return client.post("/api/v1/auth/login", json={"username": username, "password": password})


def test_a_user_name_is_refused_after_too_many_failed_logins(limited):
    from lancy import events

    for _ in range(3):
        assert _try(limited, "anna", "wrong").status_code == 401
    # The right password no longer reaches the account, and the wait is given.
    r = _try(limited, "Anna")
    assert r.status_code == 429 and 0 < int(r.headers["Retry-After"]) <= 15 * 60
    # Another user name from the same address still may log in.
    assert _try(limited, "admin").status_code == 200
    logged = [(e["outcome"], e["username"], e["address"]) for e in events.query(kind="login")["events"]]
    assert logged == [("success", "admin", "testclient"), ("blocked", "anna", "testclient")] + \
        [("failed", "anna", "testclient")] * 3
    assert all(PASSWORD not in str(e) and "wrong" not in str(e) for e in events.query()["events"])


def test_a_successful_login_resets_the_user_names_count(limited):
    for _ in range(2):
        _try(limited, "anna", "wrong")
    assert _try(limited, "anna").status_code == 200
    for _ in range(2):
        _try(limited, "anna", "wrong")
    assert _try(limited, "anna").status_code == 200


def test_an_address_is_refused_after_too_many_failed_logins(limited):
    for name in ("x1", "x2", "x3", "x4", "x5"):
        assert _try(limited, name, "wrong").status_code == 401
    assert _try(limited, "anna").status_code == 429


def test_the_limit_ends_with_the_window(limited, monkeypatch):
    from datetime import timedelta

    from lancy import events

    for _ in range(3):
        _try(limited, "anna", "wrong")
    assert _try(limited, "anna").status_code == 429
    later = events.now() + timedelta(minutes=16)
    monkeypatch.setattr(events, "now", lambda: later)
    monkeypatch.setattr(auth, "now", lambda: later)
    assert _try(limited, "anna").status_code == 200


def test_admins_read_the_event_log(limited):
    _try(limited, "anna", "wrong")
    admin = {"Authorization": f"Bearer {_try(limited, 'admin').json()['token']}"}
    anna = {"Authorization": f"Bearer {_try(limited, 'anna').json()['token']}"}
    assert limited.get("/api/v1/admin/events", headers=anna).status_code == 403
    page = limited.get("/api/v1/admin/events?kind=login&outcome=failed", headers=admin).json()
    assert page["total"] == 1 and page["events"][0]["username"] == "anna"
    assert limited.get("/api/v1/admin/events?days=1&limit=2", headers=admin).json()["total"] == 3
    # Every kind the event log records can be filtered on.
    for kind in events.KINDS:
        assert limited.get(f"/api/v1/admin/events?kind={kind}", headers=admin).status_code == 200


def test_the_chunk_browser_shows_only_readable_kbs(client, setup, monkeypatch):
    admin, anna = setup
    asked = []

    async def browse(os_client, index, kb, doc, text, offset, limit, filters=None):
        asked.append(kb)
        return {"total": 1, "documents": [{"doc": "d.pdf", "chunks": 1}],
                "chunks": [Document(id="c1", content="t", meta={"doc": "d.pdf", "chunk_index": 0, "tokens": 3})]}

    monkeypatch.setattr(search, "browse", browse)
    monkeypatch.setattr(clients, "os_client", None)
    page = client.get("/api/v1/kbs/a/chunks", headers=anna).json()
    assert (page["total"], page["chunks"][0]["chunk_index"], page["chunks"][0]["score"]) == (1, 0, 0.0)
    assert client.get("/api/v1/kbs/b/chunks", headers=anna).status_code == 404
    reader = _token(client, admin, kbs=["b"], scopes=["chunks:read"])
    assert client.get("/api/v1/kbs/b/chunks", headers=reader).status_code == 200
    assert client.get("/api/v1/kbs/a/chunks", headers=reader).status_code == 404
    no_scope = _token(client, admin, kbs=["b"], scopes=["search"])
    assert client.get("/api/v1/kbs/b/chunks", headers=no_scope).status_code == 403
    assert asked == ["a", "b"]

    async def find_documents(os_client, index, kb, name, limit, filters=None):
        asked.append((kb, name))
        return {"total": 0, "documents": []}

    monkeypatch.setattr(search, "find_documents", find_documents)
    assert client.get("/api/v1/kbs/a/chunk-documents?name=8D", headers=anna).status_code == 200
    assert client.get("/api/v1/kbs/b/chunk-documents", headers=anna).status_code == 404
    assert client.get("/api/v1/kbs/b/chunk-documents", headers=no_scope).status_code == 403
    assert asked[-1] == ("a", "8D")


def test_the_health_check_needs_no_login(app_db):
    r = TestClient(api.app).get("/healthz")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


def test_a_ca_file_that_is_not_there_stops_the_start(monkeypatch, tmp_path):
    """Not every login page later: settings refuse it at once."""
    from pydantic import ValidationError

    from lancy.config import Settings

    monkeypatch.setenv("LDAP_CA_FILE", str(tmp_path / "missing.pem"))
    with pytest.raises(ValidationError, match="ldap_ca_file"):
        Settings()
    (tmp_path / "ca.pem").write_text("-----BEGIN CERTIFICATE-----\n")
    monkeypatch.setenv("LDAP_CA_FILE", str(tmp_path / "ca.pem"))
    assert Settings().ldap_ca_file == tmp_path / "ca.pem"



def test_an_admin_resets_a_local_password(client, setup):
    admin, anna = setup
    users = {u["username"]: u for u in client.get("/api/v1/admin/users", headers=admin).json()}
    path = f"/api/v1/admin/users/{users['anna']['id']}/password"
    assert client.put(path, json={"password": "new horse battery"}, headers=anna).status_code == 403
    assert client.put(path, json={"password": "short"}, headers=admin).status_code == 422
    assert client.put("/api/v1/admin/users/nobody/password", json={"password": "new horse battery"},
                      headers=admin).status_code == 404
    assert client.put(path, json={"password": "new horse battery"}, headers=admin).status_code == 200
    # Her sessions end; the new password logs in, the old one not.
    assert client.get("/api/v1/auth/me", headers=anna).status_code == 401
    assert client.post("/api/v1/auth/login", json={"username": "anna", "password": PASSWORD}).status_code == 401
    _login(client, "anna", "new horse battery")
    logged = client.get("/api/v1/admin/events", params={"kind": "admin"}, headers=admin).json()["events"]
    assert [(e["outcome"], e["username"], e["subject"]) for e in logged] == [("password_set", "admin", "anna")]


class _DeletingIndex:
    def __init__(self):
        self.queries = []

    async def delete_by_query(self, index, body, params):
        self.queries.append(body["query"])
        return {"deleted": 7}


def test_deleting_a_kb_removes_its_content_and_keeps_its_answer_records(client, setup, monkeypatch, tmp_path):
    from lancy import db, kbs

    admin, anna = setup
    index = _DeletingIndex()
    monkeypatch.setattr(clients, "os_client", index)
    monkeypatch.setenv("INTAKE_DIR", str(tmp_path / "intake"))
    settings.cache_clear()
    pushed = tmp_path / "intake" / "a" / "D" / "x.pdf"
    pushed.parent.mkdir(parents=True)
    pushed.write_bytes(b"%PDF")
    token = _token(client, admin, kbs=["a"], scopes=["documents:read"])
    db.run(lambda con: con.execute(
        "INSERT INTO document_version (kb, doc_id, revision, version, filename, content_hash, metadata, status,"
        " pushed_at) VALUES ('a', 'D', 'A', '1', 'x.pdf', 'h', '{}', 'indexed', 'now')"))
    db.run(lambda con: con.execute(
        "INSERT INTO batch_job (id, owner, kb, title, questions, status, created_at) VALUES"
        " ('j', 'o', 'a', 't', '[]', 'done', 'now')"))
    aid = asyncio.run(records.write("u", "a", "q", Answer("answered", [], "", {}, "de"), "m", "p", {}, {}, []))

    # Not while an ingest job on it is queued.
    db.run(lambda con: con.execute(
        "INSERT INTO intake_job (id, kb, doc_id, revision, version, delete_previous, state, created_at) VALUES"
        " ('q', 'a', 'D', 'A', '2', 0, 'queued', 'now')"))
    assert client.delete("/api/v1/admin/kbs/a", headers=admin).status_code == 409
    db.run(lambda con: con.execute("UPDATE intake_job SET state = 'done'"))

    assert client.delete("/api/v1/admin/kbs/a", headers=anna).status_code == 403
    r = client.delete("/api/v1/admin/kbs/a", headers=admin)
    assert r.json() == {"name": "a", "chunks": 7, "versions": 1, "batch_jobs": 1}
    assert index.queries == [{"term": {"kb": "a"}}]
    assert [kb["name"] for kb in client.get("/api/v1/admin/kbs", headers=admin).json()] == ["b"]
    assert client.get("/api/v1/kbs", headers=anna).json() == []
    assert client.get("/api/v1/kbs/a/documents", headers=token).status_code == 404
    assert not pushed.exists()
    assert db.run(lambda con: [con.execute(f"SELECT count(*) FROM {t} WHERE kb = 'a'").fetchone()[0] for t in
                               ("document_version", "intake_job", "batch_job", "api_token_kb", "kb_access")]) == [0] * 5
    # The answer records stay, for admins.
    assert client.get(f"/api/v1/answers/{aid}", headers=admin).status_code == 200
    assert client.delete("/api/v1/admin/kbs/a", headers=admin).status_code == 404
    assert not asyncio.run(kbs.delete(index, "a"))
    logged = client.get("/api/v1/admin/events", params={"kind": "admin"}, headers=admin).json()["events"]
    assert [(e["outcome"], e["kb"], e["detail"]["chunks"]) for e in logged] == [("kb_deleted", "a", 7)]

    # Defense in depth: never rmtree outside INTAKE_DIR (e.g. a symlinked folder).
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = outside / "keep.txt"
    sentinel.write_text("keep")
    (tmp_path / "intake" / "b").symlink_to(outside)
    assert client.delete("/api/v1/admin/kbs/b", headers=admin).status_code == 200
    assert sentinel.exists()
