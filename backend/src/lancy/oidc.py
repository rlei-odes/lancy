"""Login through an OpenID Connect provider (Keycloak, Entra ID, …).

The authorization code flow with PKCE, as a confidential client: `start`
sends the browser to the provider with a fresh state, nonce and code
challenge; the provider sends it back to `{public_url}/api/v1/auth/oidc/
callback`, where `finish` exchanges the code for tokens at the token endpoint
(the client secret in HTTP Basic, the code verifier with it) and reads the
user from the ID token and the userinfo endpoint.

The ID token's signature is not verified: the token comes straight from the
token endpoint over TLS (certificate verified), in exchange for a code bound
to this client by its secret and to this login by the PKCE verifier, which
OpenID Connect Core 1.0, 3.1.3.7 (6) allows in place of the signature. Its
issuer, audience, expiry and nonce are checked. This keeps a JWT and crypto
library out of the backend; the issuer must be https.

Pending logins live in `oidc_login` for ten minutes, one row per state. A
real login's state is also kept in an HttpOnly cookie of the browser that
started it, and the callback takes only that browser's state: otherwise a
link to the callback with someone else's state would log the victim in as
that someone (login CSRF). A test login (an admin trying unsaved settings) carries those settings and
keeps its result there instead of creating a session.
"""

import base64
import hashlib
import json
import secrets
import ssl
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import httpx

from lancy import db
from lancy.config import settings
from lancy.directory import Directory, Steps, describe

PENDING_MINUTES = 10
TIMEOUT_S = 10
# Seconds of clock difference accepted between Lancy and the provider.
LEEWAY_S = 60


class LoginError(Exception):
    """A login that did not complete; the message says why, without secrets."""


def _iso(t: datetime) -> str:
    return t.isoformat(timespec="milliseconds")


def _client(d: Directory) -> httpx.Client:
    verify: ssl.SSLContext | bool = True
    if d.oidc_ca_pem:
        verify = ssl.create_default_context(cadata=d.oidc_ca_pem)
    return httpx.Client(verify=verify, timeout=TIMEOUT_S)


def _secret() -> str:
    secret = settings().oidc_client_secret
    if secret is None:
        raise LoginError("OIDC_CLIENT_SECRET is not set")
    return secret.get_secret_value()


def _json(r: httpx.Response, what: str) -> dict:
    """A provider's JSON answer; a proxy's HTML error page is a LoginError,
    not an unhandled decode error."""
    try:
        data = r.json()
    except ValueError as exc:
        raise LoginError(f"{what}: HTTP {r.status_code}, not JSON") from exc
    if not isinstance(data, dict):
        raise LoginError(f"{what}: HTTP {r.status_code}, not a JSON object")
    return data


def _error(r: httpx.Response) -> str:
    """The OAuth `error` of a refused request, if it says one."""
    try:
        data = r.json()
    except ValueError:
        return ""
    return str(data.get("error", "")) if isinstance(data, dict) else ""


def discovery(d: Directory) -> dict:
    """The provider's discovery document; its issuer must be the configured
    one. Blocking."""
    issuer = (d.oidc_issuer or "").rstrip("/")
    with _client(d) as http:
        r = http.get(f"{issuer}/.well-known/openid-configuration")
    if r.status_code != 200:
        raise LoginError(f"discovery: HTTP {r.status_code} from {issuer}/.well-known/openid-configuration")
    doc = _json(r, "discovery")
    if doc.get("issuer", "").rstrip("/") != issuer:
        raise LoginError(f"discovery: the document names the issuer {doc.get('issuer')!r}, not {issuer!r}")
    for key in ("authorization_endpoint", "token_endpoint"):
        if not doc.get(key):
            raise LoginError(f"discovery: no {key}")
    return doc


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def start(d: Directory, test_by: str | None = None) -> str:
    """The provider's login address for a new pending login. `test_by` (an
    admin's user ID) marks a test of the settings `d`, which the callback
    then uses instead of the saved ones. Blocking."""
    if problems := d.problems():
        raise LoginError(describe(problems))
    doc = discovery(d)
    state, nonce, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    now = datetime.now(UTC)

    def tx(con):
        con.execute("DELETE FROM oidc_login WHERE created_at < ?", (_iso(now - timedelta(minutes=PENDING_MINUTES)),))
        con.execute(
            "INSERT INTO oidc_login (state, nonce, verifier, test_by, settings, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (state, nonce, verifier, test_by, json.dumps(vars(d)) if test_by else None, _iso(now)))

    db.run(tx)
    query = urlencode({
        "response_type": "code",
        "client_id": d.oidc_client_id,
        "redirect_uri": d.redirect_uri(),
        "scope": d.oidc_scopes,
        "state": state,
        "nonce": nonce,
        "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()),
        "code_challenge_method": "S256",
    })
    return f"{doc['authorization_endpoint']}?{query}"


def pending(state: str) -> dict | None:
    """The pending login of this state, if it has not expired. Blocking."""
    row = db.run(lambda con: con.execute(
        "SELECT state, nonce, verifier, test_by, settings, result, created_at FROM oidc_login WHERE state = ?",
        (state,)).fetchone())
    if row is None:
        return None
    p = dict(zip(["state", "nonce", "verifier", "test_by", "settings", "result", "created_at"], row))
    if datetime.fromisoformat(p["created_at"]) < datetime.now(UTC) - timedelta(minutes=PENDING_MINUTES):
        return None
    p["settings"] = Directory(**json.loads(p["settings"])) if p["settings"] else None
    p["result"] = json.loads(p["result"]) if p["result"] else None
    return p


def take(state: str) -> bool:
    """Consume a pending login's state: True for the one caller that removed
    it, so a state is used once even by two callbacks at the same time. Blocking."""
    return bool(db.run(lambda con: con.execute(
        "DELETE FROM oidc_login WHERE state = ? RETURNING state", (state,)).fetchall()))


def keep_result(state: str, result: dict) -> None:
    db.run(lambda con: con.execute("UPDATE oidc_login SET result = ? WHERE state = ?",
                                   (json.dumps(result, ensure_ascii=False), state)))


def _claims(id_token: str) -> dict:
    try:
        payload = id_token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError) as exc:
        raise LoginError("the ID token is not a JWT") from exc


def _check(claims: dict, issuer: str, client_id: str, nonce: str) -> None:
    """The ID token's issuer, audience, expiry and nonce (signature: see the module docstring)."""
    if claims.get("iss", "").rstrip("/") != issuer.rstrip("/"):
        raise LoginError(f"the ID token's issuer is {claims.get('iss')!r}")
    aud = claims.get("aud")
    audiences = aud if isinstance(aud, list) else [aud]
    if client_id not in audiences or (len(audiences) > 1 and claims.get("azp") != client_id):
        raise LoginError("the ID token is not for this client")
    if not isinstance(claims.get("exp"), (int, float)) or claims["exp"] < time.time() - LEEWAY_S:
        raise LoginError("the ID token has expired")
    if claims.get("nonce") != nonce:
        raise LoginError("the ID token's nonce does not match this login")


def finish(d: Directory, p: dict, code: str) -> dict:
    """Exchange the code of the pending login `p` and read the user:
    {username, display_name, groups (lower case), claims (names only)}.
    Raises LoginError. Blocking."""
    doc = discovery(d)
    with _client(d) as http:
        r = http.post(doc["token_endpoint"], auth=(d.oidc_client_id, _secret()), data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": d.redirect_uri(),
            "code_verifier": p["verifier"],
        })
        if r.status_code != 200:
            raise LoginError(f"token endpoint: HTTP {r.status_code} {_error(r)}".strip())
        tokens = _json(r, "token endpoint")
        if "id_token" not in tokens:
            raise LoginError("the token response has no ID token: is openid among the scopes?")
        claims = _claims(tokens["id_token"])
        _check(claims, doc["issuer"], d.oidc_client_id, p["nonce"])
        # The userinfo endpoint may carry claims the ID token leaves out
        # (groups, often); it must name the same subject.
        if doc.get("userinfo_endpoint") and tokens.get("access_token"):
            u = http.get(doc["userinfo_endpoint"], headers={"Authorization": f"Bearer {tokens['access_token']}"})
            info = _json(u, "userinfo endpoint") if u.status_code == 200 else {}
            if info.get("sub") == claims.get("sub"):
                claims = {**info, **claims}
    username = claims.get(d.oidc_username_claim)
    if not isinstance(username, str) or not username.strip():
        raise LoginError(f"no {d.oidc_username_claim!r} claim; claims: {', '.join(sorted(claims))}")
    display_name = claims.get(d.oidc_display_name_claim)
    raw = claims.get(d.oidc_groups_claim) or []
    groups = sorted({str(g).casefold() for g in (raw if isinstance(raw, list) else [raw])})
    return {
        "username": username.strip().casefold(),
        "display_name": display_name if isinstance(display_name, str) and display_name else username,
        "groups": groups,
        "claims": sorted(claims),
    }


def check(d: Directory) -> list[dict]:
    """The OIDC settings tried without any user: discovery, the endpoints,
    and the client: a client credentials request tells a wrong client ID or
    secret ("invalid_client") from a client that is right but not allowed
    that grant. Stops at the first failure. Blocking."""
    t = Steps(["settings", "discovery", "client"])
    if problems := d.problems():
        return t.fail(describe(problems))
    t.ok(f"complete; register {d.redirect_uri()} as the redirect URI")
    try:
        doc = discovery(d)
    except (LoginError, httpx.HTTPError) as exc:
        return t.fail(str(exc) or type(exc).__name__)
    t.ok(f"{d.oidc_issuer}: login at {doc['authorization_endpoint']}")
    try:
        with _client(d) as http:
            r = http.post(doc["token_endpoint"], auth=(d.oidc_client_id, _secret()),
                          data={"grant_type": "client_credentials"})
    except (LoginError, httpx.HTTPError) as exc:
        return t.fail(str(exc) or type(exc).__name__)
    error = r.json().get("error") if r.content and r.headers.get("content-type", "").startswith("application/json") else None
    if r.status_code == 200 or error in ("unauthorized_client", "unsupported_grant_type", "invalid_scope"):
        t.ok(f"client {d.oidc_client_id} and its secret accepted")
    elif error == "invalid_client":
        return t.fail(f"client {d.oidc_client_id} or OIDC_CLIENT_SECRET refused")
    else:
        return t.fail(f"token endpoint: HTTP {r.status_code} {error or ''}".strip())
    return t.steps
