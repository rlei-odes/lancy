"""Users and groups of the test directory, for Lancy's LDAP login tests.

    TEST_PASSWORD=… python3 add-users.py

Run on the host of the lldap container, next to its .env. Every user gets
TEST_PASSWORD. Groups: `qm` and `hr` (KB access), `lancy-admins` (Lancy's
ADMIN_GROUP). Users already there are left as they are, their groups added.
"""

import json
import os
import subprocess
import urllib.request
from pathlib import Path

URL = "http://127.0.0.1:17170"
USERS = {
    "anna": ("Anna Muster", ["qm"]),
    "ben": ("Ben Beispiel", ["hr"]),
    "carla": ("Carla Admin", ["qm", "lancy-admins"]),
}

env = dict(line.split("=", 1) for line in Path(".env").read_text().splitlines() if "=" in line and not line.startswith("#"))
admin_password = env["LLDAP_ADMIN_PASSWORD"]
test_password = os.environ["TEST_PASSWORD"]


def post(path: str, body: dict, token: str | None = None) -> dict:
    headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})}
    req = urllib.request.Request(URL + path, data=json.dumps(body).encode(), headers=headers)
    with urllib.request.urlopen(req) as r:
        return json.load(r)


def gql(query: str, token: str, **variables) -> dict:
    r = post("/api/graphql", {"query": query, "variables": variables}, token)
    if r.get("errors") and not all("already exists" in e["message"] or "UNIQUE" in e["message"] for e in r["errors"]):
        raise RuntimeError(r["errors"])
    return r.get("data") or {}


token = post("/auth/simple/login", {"username": "admin", "password": admin_password})["token"]
groups = {g["displayName"]: g["id"] for g in gql("{ groups { id displayName } }", token)["groups"]}
for name in {g for _, gs in USERS.values() for g in gs} - groups.keys():
    groups[name] = gql("mutation($n: String!) { createGroup(name: $n) { id } }", token, n=name)["createGroup"]["id"]
for uid, (display_name, user_groups) in USERS.items():
    gql("mutation($u: CreateUserInput!) { createUser(user: $u) { id } }", token,
        u={"id": uid, "email": f"{uid}@lancy.test", "displayName": display_name})
    for g in user_groups:
        gql("mutation($u: String!, $g: Int!) { addUserToGroup(userId: $u, groupId: $g) { ok } }", token, u=uid, g=groups[g])
    subprocess.run(
        ["docker", "compose", "exec", "-T", "lldap", "/app/lldap_set_password", "--base-url", "http://localhost:17170",
         "--admin-username", "admin", "--admin-password", admin_password, "--username", uid, "--password", test_password],
        check=True, stdout=subprocess.DEVNULL,
    )
    print(uid, user_groups)
