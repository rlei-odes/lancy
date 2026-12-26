"""Logging in and out: with a password (the directory or a local account),
or through an OIDC provider; who is logged in."""

import asyncio
import logging
import math
import secrets
from urllib.parse import parse_qs, urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from ldap3.core.exceptions import LDAPException
from pydantic import BaseModel

from lancy import answer, auth, directory, events, kbs, oidc
from lancy.config import settings
from lancy.deps import SESSION_COOKIE, current_user, token_of

logger = logging.getLogger("lancy.routes.auth")

router = APIRouter()


class LoginRequest(BaseModel):
    username: str
    password: str


class KbOut(BaseModel):
    name: str
    title: str
    # What a new inquiry's filter starts with (lancy.filters.default_filters); empty: nothing.
    default_filters: dict = {}


class Me(BaseModel):
    id: str
    username: str
    display_name: str
    source: auth.AccountSource  # /auth/me takes sessions only, never a token
    is_admin: bool
    groups: list[str]
    kbs: list[KbOut]
    # The thinking levels an answer may be given (LLM_THINKING_LEVELS; empty for a model without), and the default.
    thinking_levels: list[str] = []
    thinking_default: str | None = None


async def _me(user: auth.User) -> Me:
    return Me(id=user.id, username=user.username, display_name=user.display_name, source=user.source,
              is_admin=user.is_admin, groups=sorted(user.groups), kbs=await asyncio.to_thread(kbs.readable, user),
              thinking_levels=answer.thinking_levels(), thinking_default=answer.thinking_default())


@router.post("/api/v1/auth/login")
async def login(request: LoginRequest, http: Request, response: Response) -> dict:
    """Log in with the directory account (or a local one, in development).
    Sets the session cookie and returns the token for Bearer use. After too
    many failed logins for the user name or from the address, 429 with
    Retry-After, without asking the directory. Every attempt is logged."""
    # The client's address; behind the frontend, uvicorn takes it from
    # X-Forwarded-For when the proxy is in FORWARDED_ALLOW_IPS.
    address = http.client.host if http.client else None
    name = auth.login_name(request.username)

    def log(outcome: str, user_id: str | None = None) -> None:
        events.record("login", outcome, user_id=user_id, username=name, address=address)

    if (wait := await asyncio.to_thread(auth.login_wait, request.username, address)) is not None:
        await asyncio.to_thread(log, "blocked")
        raise HTTPException(status_code=429, detail="too many failed logins; try again later",
                            headers={"Retry-After": str(math.ceil(wait))})
    try:
        token = await asyncio.to_thread(auth.login, request.username, request.password)
    except LDAPException as exc:
        logger.error("login: directory not reachable: %s: %s", type(exc).__name__, exc)
        await asyncio.to_thread(log, "error")
        raise HTTPException(status_code=503, detail="directory not reachable") from exc
    if token is None:
        await asyncio.to_thread(log, "failed")
        raise HTTPException(status_code=401, detail="wrong user name or password")
    s = settings()
    response.set_cookie(SESSION_COOKIE, token, max_age=int(s.session_hours * 3600), httponly=True,
                        secure=s.cookie_secure, samesite="lax")
    user = await asyncio.to_thread(auth.session_user, token)
    await asyncio.to_thread(log, "success", user.id)
    return {"token": token, "user": await _me(user)}


@router.post("/api/v1/auth/logout", status_code=204)
async def logout(request: Request, response: Response) -> None:
    if token := token_of(request):
        await asyncio.to_thread(auth.logout, token)
    response.delete_cookie(SESSION_COOKIE)


@router.get("/api/v1/auth/me")
async def me(user: auth.User = Depends(current_user)) -> Me:
    """The logged-in user, their groups and the KBs they may read."""
    return await _me(user)



@router.get("/api/v1/auth/methods")
async def login_methods() -> dict:
    """How the login page lets users in: the method ("ldap": user name and
    password; "oidc": a button to the provider), and whether local accounts
    may log in with a password besides it."""
    d = await asyncio.to_thread(directory.load)
    return {"method": d.method, "local_login": settings().local_login}


OIDC_STATE_COOKIE = "lancy_oidc_state"
OIDC_COOKIE_PATH = "/api/v1/auth/oidc"


def _oidc_done(response: RedirectResponse) -> RedirectResponse:
    """The real login's state cookie is spent, whatever the outcome."""
    response.delete_cookie(OIDC_STATE_COOKIE, path=OIDC_COOKIE_PATH, httponly=True,
                           secure=settings().cookie_secure, samesite="lax")
    return response


@router.get("/api/v1/auth/oidc/login")
async def oidc_login_start() -> RedirectResponse:
    """Send the browser to the OIDC provider."""
    d = await asyncio.to_thread(directory.load)
    if d.method != "oidc":
        raise HTTPException(status_code=404, detail="login through an OIDC provider is not set up")
    try:
        url = await asyncio.to_thread(oidc.start, d)
    except (oidc.LoginError, httpx.HTTPError) as exc:
        logger.error("OIDC login not started: %s", exc)
        return RedirectResponse("/login?error=oidc", status_code=303)
    response = RedirectResponse(url, status_code=303)
    response.set_cookie(OIDC_STATE_COOKIE, parse_qs(urlparse(url).query)["state"][0],
                        max_age=oidc.PENDING_MINUTES * 60, path=OIDC_COOKIE_PATH, httponly=True,
                        secure=settings().cookie_secure, samesite="lax")
    return response


@router.get("/api/v1/auth/oidc/callback")
async def oidc_callback(http: Request, state: str = "", code: str = "", error: str = "") -> RedirectResponse:
    """Where the OIDC provider sends the browser back to. A real login gets a
    session and lands on the chat; a test login keeps its result and lands
    on the page that reports it. Every login is logged."""
    address = http.client.host if http.client else None
    p = await asyncio.to_thread(oidc.pending, state) if state else None
    refused = "unknown or expired state" if p is None else None
    if p is not None and p["test_by"] is None:
        # A real login: only the browser that started it, and only once.
        if not secrets.compare_digest(http.cookies.get(OIDC_STATE_COOKIE, ""), state):
            refused = "state not started by this browser"
        elif not await asyncio.to_thread(oidc.take, state):
            refused = "unknown or expired state"
    if refused:
        await asyncio.to_thread(lambda: events.record("login", "failed", address=address,
                                                      detail={"method": "oidc", "error": refused}))
        return _oidc_done(RedirectResponse("/login?error=oidc", status_code=303))
    test = p["test_by"] is not None
    d = p["settings"] if test else await asyncio.to_thread(directory.load)
    steps = directory.Steps(["provider", "token", "user", "groups", "admin group"], frozenset({"admin group"}))
    try:
        if error:
            raise oidc.LoginError(f"the provider answered {error!r}")
        steps.ok("signed in at the provider")
        found = await asyncio.to_thread(oidc.finish, d, p, code)
        steps.ok(f"ID token checked; claims: {', '.join(found['claims'])}")
    except (oidc.LoginError, httpx.HTTPError) as exc:
        detail = str(exc) or type(exc).__name__
        if test:
            await asyncio.to_thread(oidc.keep_result, state, steps.fail(detail))
            return RedirectResponse(f"/admin/oidc-test?state={state}", status_code=303)
        await asyncio.to_thread(lambda: events.record("login", "failed", address=address,
                                                      detail={"method": "oidc", "error": detail}))
        logger.warning("OIDC login failed: %s", detail)
        return _oidc_done(RedirectResponse("/login?error=oidc", status_code=303))
    if test:
        steps.ok(f"{found['username']} ({found['display_name']})")
        if found["groups"]:
            steps.ok(f"{len(found['groups'])} groups: {', '.join(found['groups'][:5])}"
                     f"{', …' if len(found['groups']) > 5 else ''}")
        else:
            steps.fail(f"no groups in the {d.oidc_groups_claim!r} claim; without groups the user reads no KB")
        if len(steps.steps) == 4:
            if d.oidc_admin_group:
                member = d.oidc_admin_group.casefold() in found["groups"]
                steps.add(member, "the test user is in it" if member else "the test user is not in it")
            else:
                steps.skip("none set: only local accounts administer Lancy")
        await asyncio.to_thread(oidc.keep_result, state, steps.steps)
        return RedirectResponse(f"/admin/oidc-test?state={state}", status_code=303)
    session = await asyncio.to_thread(auth.oidc_login, found["username"], found["display_name"], found["groups"],
                                      d.oidc_admin_group)
    if session is None:
        await asyncio.to_thread(lambda: events.record("login", "failed", username=found["username"], address=address,
                                                      detail={"method": "oidc", "error": "account disabled"}))
        return _oidc_done(RedirectResponse("/login?error=disabled", status_code=303))
    token, user_id = session
    await asyncio.to_thread(lambda: events.record("login", "success", user_id=user_id, username=found["username"],
                                                  address=address, detail={"method": "oidc"}))
    s = settings()
    response = _oidc_done(RedirectResponse("/", status_code=303))
    response.set_cookie(SESSION_COOKIE, token, max_age=int(s.session_hours * 3600), httponly=True,
                        secure=s.cookie_secure, samesite="lax")
    return response
