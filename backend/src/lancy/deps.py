"""What the HTTP routes depend on: who calls (a session or an API token
holding a scope) and which KBs they may reach."""

import asyncio

from fastapi import Depends, HTTPException, Request

from lancy import auth, kbs, tokens


SESSION_COOKIE = "lancy_session"


def token_of(request: Request) -> str | None:
    """The caller's token: the session cookie, or a Bearer header."""
    header = request.headers.get("authorization", "")
    if header.startswith("Bearer "):
        return header.removeprefix("Bearer ").strip()
    return request.cookies.get(SESSION_COOKIE)


async def current_user(request: Request) -> auth.User:
    token = token_of(request)
    user = None
    if token and token.startswith(auth.SESSION_PREFIX):
        user = await asyncio.to_thread(auth.session_user, token)
    if user is None:
        raise HTTPException(status_code=401, detail="not logged in, or the session has ended")
    return user


async def admin_user(user: auth.User = Depends(current_user)) -> auth.User:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="admins only")
    return user


async def readable_kb(kb: str, user: auth.User) -> None:
    """404 for a KB the user may not read, as for one that does not exist."""
    if not await asyncio.to_thread(kbs.can_read, user, kb):
        raise HTTPException(status_code=404, detail="no such KB")


async def api_token(request: Request, scope: str | None) -> auth.User | None:
    """The caller as an API token (lancy.tokens) holding `scope` (None: any);
    None when the request carries no API token."""
    token = token_of(request)
    if not token or not token.startswith(tokens.PREFIX):
        return None
    t = await asyncio.to_thread(tokens.lookup, token)
    if t is None:
        raise HTTPException(status_code=401, detail="invalid API token")
    if scope is not None and scope not in t.scopes:
        raise HTTPException(status_code=403, detail=f"the API token lacks the scope {scope}")
    return auth.token_user(t)


def caller(scope: str | None):
    """A logged-in user, or an API token holding `scope` (None: any). A
    token reads only its KBs (lancy.kbs.readable)."""
    async def dependency(request: Request) -> auth.User:
        return await api_token(request, scope) or await current_user(request)
    return dependency


def intake_caller(scope: str):
    """An API token holding `scope`, or an admin session: the intake routes."""
    async def dependency(request: Request) -> auth.User:
        return await api_token(request, scope) or await admin_user(await current_user(request))
    return dependency


async def intake_kb(user: auth.User, kb: str) -> None:
    """404 for a KB outside an API token's KBs, as for one that does not exist."""
    if user.token is not None and kb not in await asyncio.to_thread(tokens.kbs_of, user.token):
        raise HTTPException(status_code=404, detail="no such KB")


ADMIN = [Depends(admin_user)]
