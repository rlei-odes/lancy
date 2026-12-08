"""Login through an OIDC provider (lancy.oidc and the API's routes), offline:
a provider simulated with httpx's MockTransport (discovery, token, userinfo),
a fresh app database."""

import base64
import json
import time
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from lancy import api, auth, events, oidc
from lancy.config import settings

ISSUER = "https://idp.test/realms/lancy"
PASSWORD = "correct horse battery"
SETTINGS = {"method": "oidc", "oidc_issuer": ISSUER, "oidc_client_id": "lancy", "public_url": "https://lancy.test",
            "oidc_admin_group": "/lancy-admins"}


def _jwt(claims: dict) -> str:
    part = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()  # noqa: E731
    return f"{part({'alg': 'RS256'})}.{part(claims)}.signature"


class Provider:
    """The provider's side: its user, and what a test changes about its answers."""

    def __init__(self):
        self.groups = ["/qm", "/lancy-admins"]
        self.issuer = ISSUER
        self.nonce: str | None = None  # the nonce of the last authorization request
        self.wrong_nonce = False
        self.secret = "client-secret"
        self.token_requests: list[dict] = []
        self.html_error = False  # the token endpoint behind a proxy that answers with an HTML page

    def handle(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == f"{ISSUER}/.well-known/openid-configuration":
            return httpx.Response(200, json={
                "issuer": self.issuer, "authorization_endpoint": f"{ISSUER}/auth",
                "token_endpoint": f"{ISSUER}/token", "userinfo_endpoint": f"{ISSUER}/userinfo"})
        if url == f"{ISSUER}/token" and self.html_error:
            return httpx.Response(502, text="<html><body>Bad Gateway</body></html>")
        if url == f"{ISSUER}/token":
            form = parse_qs(request.content.decode())
            self.token_requests.append(form)
            user, _, secret = base64.b64decode(request.headers["authorization"].split()[1]).decode().partition(":")
            if (user, secret) != ("lancy", self.secret):
                return httpx.Response(401, json={"error": "invalid_client"})
            if form["grant_type"] == ["client_credentials"]:
                return httpx.Response(400, json={"error": "unauthorized_client"})
            claims = {"iss": self.issuer, "aud": "lancy", "sub": "u-1", "exp": time.time() + 300,
                      "nonce": "other" if self.wrong_nonce else self.nonce, "preferred_username": "Carla",
                      "name": "Carla Admin"}
            return httpx.Response(200, json={"id_token": _jwt(claims), "access_token": "at"})
        if url == f"{ISSUER}/userinfo":
            return httpx.Response(200, json={"sub": "u-1", "groups": self.groups})
        return httpx.Response(404)


@pytest.fixture
def provider(app_db, monkeypatch):
    monkeypatch.setenv("OIDC_CLIENT_SECRET", "client-secret")
    settings.cache_clear()
    p = Provider()
    monkeypatch.setattr(oidc, "_client", lambda d: httpx.Client(transport=httpx.MockTransport(p.handle)))
    yield p
    settings.cache_clear()


@pytest.fixture
def client(provider):
    c = TestClient(api.app, follow_redirects=False)
    auth.create_local_user("admin", PASSWORD, "Admin", [], is_admin=True)
    token = c.post("/api/v1/auth/login", json={"username": "admin", "password": PASSWORD}).json()["token"]
    c.cookies.clear()
    c.headers["Authorization"] = f"Bearer {token}"
    return c


def _authorize(provider: Provider, url: str) -> str:
    """The provider's login page: remembers the nonce, returns the state."""
    query = parse_qs(urlparse(url).query)
    assert query["code_challenge_method"] == ["S256"] and query["redirect_uri"] == [
        "https://lancy.test/api/v1/auth/oidc/callback"]
    provider.nonce = query["nonce"][0]
    return query["state"][0]


def test_the_settings_are_checked_without_a_user(client, provider):
    steps = client.post("/api/v1/admin/directory/check", json=SETTINGS).json()
    assert [(s["step"], s["ok"]) for s in steps] == [("settings", True), ("discovery", True), ("client", True)]
    assert "https://lancy.test/api/v1/auth/oidc/callback" in steps[0]["detail"]
    provider.secret = "rotated"
    assert client.post("/api/v1/admin/directory/check", json=SETTINGS).json()[2]["ok"] is False


def test_a_test_login_reports_the_user_and_creates_no_session(client, provider):
    url = client.post("/api/v1/admin/directory/oidc-test", json=SETTINGS).json()["url"]
    state = _authorize(provider, url)
    r = client.get(f"/api/v1/auth/oidc/callback?state={state}&code=c1")
    assert r.status_code == 303 and r.headers["location"] == f"/admin/oidc-test?state={state}"
    assert "set-cookie" not in r.headers
    result = client.get(f"/api/v1/admin/directory/oidc-test/{state}").json()
    assert result["done"] and [(s["step"], s["ok"]) for s in result["steps"]] == [
        ("provider", True), ("token", True), ("user", True), ("groups", True), ("admin group", True)]
    assert "carla" in result["steps"][2]["detail"]
    # The PKCE verifier went with the code.
    assert provider.token_requests[-1]["code_verifier"][0]


def test_a_login_through_the_provider(client, provider):
    assert client.put("/api/v1/admin/directory", json=SETTINGS).status_code == 200
    assert client.get("/api/v1/auth/methods").json()["method"] == "oidc"
    r = client.get("/api/v1/auth/oidc/login")
    state = _authorize(provider, r.headers["location"])
    r = client.get(f"/api/v1/auth/oidc/callback?state={state}&code=c1")
    assert r.status_code == 303 and r.headers["location"] == "/"
    token = r.cookies[api.SESSION_COOKIE]
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).json()
    assert (me["source"], me["username"], me["display_name"], me["is_admin"]) == ("oidc", "carla", "Carla Admin", True)
    assert me["groups"] == ["/lancy-admins", "/qm"]
    # A state is used once.
    assert client.get(f"/api/v1/auth/oidc/callback?state={state}&code=c1").headers["location"] == "/login?error=oidc"
    assert [e["outcome"] for e in events.query(kind="login")["events"]][:2] == ["failed", "success"]


@pytest.mark.parametrize("change", ["wrong_nonce", "wrong_issuer"])
def test_a_token_that_does_not_fit_the_login_is_refused(client, provider, change):
    client.put("/api/v1/admin/directory", json=SETTINGS)
    state = _authorize(provider, client.get("/api/v1/auth/oidc/login").headers["location"])
    if change == "wrong_nonce":
        provider.wrong_nonce = True
    else:
        provider.issuer = "https://evil.test/realms/lancy"
    r = client.get(f"/api/v1/auth/oidc/callback?state={state}&code=c1")
    assert r.headers["location"] == "/login?error=oidc" and api.SESSION_COOKIE not in r.cookies


def test_a_callback_from_another_browser_is_refused(client, provider):
    """Login CSRF: the attacker starts a login, then has the victim's browser
    open the callback with the attacker's state and code."""
    client.put("/api/v1/admin/directory", json=SETTINGS)
    state = _authorize(provider, client.get("/api/v1/auth/oidc/login").headers["location"])
    victim = TestClient(api.app, follow_redirects=False)
    r = victim.get(f"/api/v1/auth/oidc/callback?state={state}&code=c1")
    assert r.headers["location"] == "/login?error=oidc" and api.SESSION_COOKIE not in r.cookies
    assert events.query(kind="login")["events"][0]["detail"]["error"] == "state not started by this browser"
    assert provider.token_requests == []


def test_a_provider_error_page_that_is_not_json_fails_the_login(client, provider):
    client.put("/api/v1/admin/directory", json=SETTINGS)
    state = _authorize(provider, client.get("/api/v1/auth/oidc/login").headers["location"])
    provider.html_error = True
    r = client.get(f"/api/v1/auth/oidc/callback?state={state}&code=c1")
    assert r.status_code == 303 and r.headers["location"] == "/login?error=oidc"
    assert "HTTP 502" in events.query(kind="login")["events"][0]["detail"]["error"]


def test_switching_the_method_keeps_the_other_methods_settings(client):
    ldap = {"method": "ldap", "url": "ldaps://dc.test:636", "bind_template": "{username}@corp.test",
            "base_dn": "dc=corp,dc=test"}
    assert client.put("/api/v1/admin/directory", json=ldap).status_code == 200
    assert client.put("/api/v1/admin/directory", json=SETTINGS).json()["url"] == "ldaps://dc.test:636"
    back = client.put("/api/v1/admin/directory", json={"method": "ldap"}).json()
    assert (back["method"], back["oidc_issuer"], back["base_dn"]) == ("ldap", ISSUER, "dc=corp,dc=test")
