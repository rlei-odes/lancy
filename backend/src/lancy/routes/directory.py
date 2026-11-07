"""The login settings (the setup page): method and fields, checks without a
user, a test login (LDAP) or a test at the OIDC provider."""

import asyncio
from dataclasses import asdict
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from lancy import auth, directory, oidc
from lancy.config import settings
from lancy.deps import ADMIN, current_user

router = APIRouter()


class DirectorySettings(BaseModel):
    """How users log in (lancy.directory.Directory): the method, and the
    fields of each; secrets stay in the environment."""
    method: Literal["ldap", "oidc"] = "ldap"
    admin_group: str | None = None
    ca_pem: str | None = None
    url: str | None = None
    bind_template: str = "{username}"
    base_dn: str = ""
    user_attribute: str = "sAMAccountName"
    display_name_attribute: str = "displayName"
    search_bind_dn: str | None = None
    timeout_s: int = Field(default=10, ge=1, le=120)
    oidc_issuer: str | None = None
    oidc_client_id: str = ""
    oidc_scopes: str = "openid profile email"
    oidc_username_claim: str = "preferred_username"
    oidc_display_name_claim: str = "name"
    oidc_groups_claim: str = "groups"
    oidc_admin_group: str | None = None
    oidc_ca_pem: str | None = None
    public_url: str | None = None


class DirectoryOut(DirectorySettings):
    # Secrets are never saved or shown: only whether the environment has
    # them (LDAP_SEARCH_BIND_PASSWORD, OIDC_CLIENT_SECRET).
    search_bind_password_set: bool
    oidc_client_secret_set: bool
    local_login: bool
    # Where the OIDC provider sends users back to; registered there.
    redirect_uri: str


class DirectoryTestRequest(BaseModel):
    settings: DirectorySettings
    username: str
    password: str


def _directory(request: DirectorySettings) -> directory.Directory:
    return directory.Directory(**request.model_dump())


@router.get("/api/v1/admin/directory", dependencies=ADMIN)
async def admin_directory() -> DirectoryOut:
    """The login settings in use: the environment's, overlaid by the saved ones."""
    d = await asyncio.to_thread(directory.load)
    s = settings()
    return DirectoryOut(**asdict(d), search_bind_password_set=s.ldap_search_bind_password is not None,
                        oidc_client_secret_set=s.oidc_client_secret is not None, local_login=s.local_login,
                        redirect_uri=d.redirect_uri())


@router.put("/api/v1/admin/directory", dependencies=ADMIN)
async def admin_save_directory(request: DirectorySettings) -> DirectoryOut:
    """Save the login settings; they apply from the next login. Fields the
    request leaves out keep their values, so the other method's settings
    stay when an admin switches. Refused while a field of the chosen method
    could not work (422, detail by field)."""
    d = await asyncio.to_thread(directory.load)
    for name in request.model_fields_set:
        setattr(d, name, getattr(request, name))
    if problems := d.problems():
        raise HTTPException(status_code=422, detail=directory.describe(problems))
    await asyncio.to_thread(directory.save, d)
    return await admin_directory()


@router.post("/api/v1/admin/directory/check", dependencies=ADMIN)
async def admin_check_directory(request: DirectorySettings) -> list[dict]:
    """The settings, unsaved, tried without any user, step by step ({step, ok,
    detail}; ok null for a step not run). LDAP: settings, connection,
    lookup account, base DN, admin group. OIDC: settings, discovery, client."""
    d = _directory(request)
    return await asyncio.to_thread(directory.check if d.method == "ldap" else oidc.check, d)


@router.post("/api/v1/admin/directory/test", dependencies=ADMIN)
async def admin_test_directory(request: DirectoryTestRequest) -> list[dict]:
    """An LDAP login with these settings, unsaved, as a test user: bind,
    entry, groups, admin group. Proves the bind name template and the groups."""
    name = auth.normalize_username(request.username)
    if name is None:
        raise HTTPException(status_code=422, detail="not a usable user name")
    return await asyncio.to_thread(directory.test_login, _directory(request.settings), name, request.password)


@router.post("/api/v1/admin/directory/oidc-test", dependencies=ADMIN)
async def admin_start_oidc_test(request: DirectorySettings, user: auth.User = Depends(current_user)) -> dict:
    """Start a test login at the OIDC provider with these settings, unsaved:
    the browser opens `url`; after the provider, the callback keeps the result
    (`GET /api/v1/admin/directory/oidc-test/{state}`) and creates no session."""
    try:
        url = await asyncio.to_thread(oidc.start, _directory(request), user.id)
    except (oidc.LoginError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=422, detail=str(exc) or type(exc).__name__) from exc
    return {"url": url}


@router.get("/api/v1/admin/directory/oidc-test/{state}", dependencies=ADMIN)
async def admin_oidc_test_result(state: str, user: auth.User = Depends(current_user)) -> dict:
    """The result of a test login this admin started: {done, steps}."""
    p = await asyncio.to_thread(oidc.pending, state)
    if p is None or p["test_by"] != user.id:
        raise HTTPException(status_code=404, detail="no such test login, or it has expired")
    return {"done": p["result"] is not None, "steps": p["result"] or []}
