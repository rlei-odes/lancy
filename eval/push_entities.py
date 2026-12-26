"""Push the synthetic entity dataset (master data, ERP events, documents)
into a KB and compare the links Lancy makes with the manifest's.

    LANCY_TOKEN=… python push_entities.py --kb entities-dev
    python push_entities.py --kb entities-dev --user admin     # asks for the password

With an admin's session it also creates the KB and reads the entity queue. With
an API token (documents:write, documents:read, entities:write, entities:read)
the KB must exist. Master data is global, not per KB: the script stops when an entity type of the same
name exists with another definition. Pushing again changes nothing that is
unchanged. `--run-now` drains the whole entity queue, other KBs' jobs included.
"""

import argparse
import getpass
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path
from urllib.parse import quote

import httpx

BASE = os.environ.get("LANCY_NEXT_URL", "http://localhost:8090").rstrip("/")
API = "/api/v1"
DATASET = Path(__file__).parent.parent / "synthetic_entities_dataset"
TYPE_FIELDS = ("label", "description", "key_pattern", "context_words", "metadata_fields")


def load(name: str) -> dict:
    return json.loads((DATASET / name).read_text())


def call(client, method: str, path: str, **kwargs):
    r = client.request(method, API + path, **kwargs)
    if r.status_code >= 400:
        sys.exit(f"{method} {path}: {r.status_code} {r.text[:500]}")
    return r.json()


def push_master(client) -> None:
    """Entity types, customers, projects, ERP events, in that order, so every
    relation and event resolves on the first pass."""
    master = load("master_data.json")
    existing = {t["type"]: t for t in call(client, "GET", "/entity-types")}
    bodies = {t["type"]: {f: t[f] for f in TYPE_FIELDS} for t in master["entity_types"]}
    for name, body in bodies.items():
        if name in existing and (old := {f: existing[name][f] for f in TYPE_FIELDS}) != body:
            sys.exit(f"entity type {name} exists with another definition, nothing pushed: {old}")
    for name, body in bodies.items():
        call(client, "PUT", f"/entity-types/{name}", json=body)
    for name in ("customer", "project"):
        items = [{k: v for k, v in e.items() if k != "type"} for e in master["entities"] if e["type"] == name]
        r = call(client, "POST", f"/entities/{name}/bulk", json={"mode": "upsert", "items": items})
        print(f"{name}: {r}")
        if r["unresolved_relations"]:
            sys.exit("unresolved relations")
    r = call(client, "POST", "/entity-events/bulk", json={"items": load("erp_events.json")["events"]})
    print(f"events: {r}")
    if r["unresolved_entities"]:
        sys.exit("unresolved entities")


def push_documents(client, kb: str) -> None:
    documents = load("manifest.json")["documents"]
    queued = 0
    for d in documents:
        path = DATASET / d["file"]
        ids = [quote(d[k], safe="") for k in ("doc_id", "revision", "version")]
        r = call(client, "PUT", f"/kbs/{kb}/documents/{ids[0]}/revisions/{ids[1]}/versions/{ids[2]}",
                 files={"file": (path.name, path.read_bytes())},
                 data={"metadata": json.dumps(d["metadata"], ensure_ascii=False), "delete_previous": "false"})
        queued += bool(r["job_id"])
    print(f"documents: {len(documents)} pushed, {queued} queued")


def wait_indexed(client, kb: str, timeout_s: int) -> None:
    end = time.monotonic() + timeout_s
    while pending := call(client, "GET", f"/kbs/{kb}/documents", params={"status": "pending"}):
        if time.monotonic() > end:
            sys.exit(f"{len(pending)} documents still pending after {timeout_s} s (is the ingest stopped?)")
        time.sleep(3)
    if failed := call(client, "GET", f"/kbs/{kb}/documents", params={"status": "failed"}):
        sys.exit("failed: " + "; ".join(f"{v['doc_id']}: {v['error']}" for v in failed))


def compare(client, kb: str) -> tuple[list[str], dict]:
    """The differences between the timelines' links and the expected ones,
    and the links as found: {(doc_id, revision): {(type, key): (role, source)}}."""
    expected = {(d["doc_id"], d["revision"]): {(x["type"], x["key"]): x["role"] for x in d["expected_links"]}
                for d in load("manifest.json")["documents"]}
    found: dict = {k: {} for k in expected}
    differences = []
    for e in load("master_data.json")["entities"]:
        ref = (e["type"], e["key"])
        t = call(client, "GET", f"/kbs/{kb}/entities/{ref[0]}/{quote(ref[1], safe='')}/timeline",
                 params={"include_mentions": "true"})
        for d in t["documents"]:
            found.setdefault((d["doc_id"], d["revision"]), {})[ref] = (d["role"], d["source"])
        events = sum(1 for x in load("erp_events.json")["events"] if {"type": ref[0], "key": ref[1]} in x["entities"])
        if t["counts"]["erp_events"] != events:
            differences.append(f"{ref[1]}: {t['counts']['erp_events']} ERP events, expected {events}")
    for doc, links in found.items():
        want = expected.get(doc, {})
        for ref in sorted(set(want) | set(links)):
            got = links.get(ref, (None, None))
            if want.get(ref) != got[0]:
                differences.append(f"{doc[0]} rev {doc[1]} -> {ref[1]}: {got[0]} ({got[1]}), expected {want.get(ref)}")
    return differences, found


def verify(client, kb: str) -> bool:
    # A document is linked right after it is indexed: allow a moment.
    for _ in range(10):
        differences, found = compare(client, kb)
        if not differences:
            break
        time.sleep(3)
    print(f"links: {sum(map(len, found.values()))} found, {len(differences)} differences")
    for line in differences:
        print("  " + line)
    print("documents without links:", ", ".join(d for (d, _), links in found.items() if not links))
    for doc in ("8D-2025-031", "CMP-2025-044", "8D-2025-046"):
        links = {ref[1]: v for ref, v in found[(doc, "1")].items()}
        print(f"by ERP reference: {doc}: {links}")
        if not any(ref[0] == "project" and v[1] == "event_ref" for ref, v in found[(doc, "1")].items()):
            differences.append(doc)
            print("  no project link by ERP reference")
    ok = not differences
    for q, want in (("M47", {"M47119", "M47205"}), ("HMT-9920", {"M47119"})):
        keys = [s["key"] for s in call(client, "GET", f"/kbs/{kb}/entities/suggest", params={"q": q})]
        print(f"suggest {q}: {keys}")
        ok = ok and want <= set(keys)
    return ok


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kb", default="entities-dev")
    ap.add_argument("--title", default="Entities Dev")
    ap.add_argument("--user", help="log in with this account; its password is asked for")
    ap.add_argument("--group", action="append", help="a group that may read the KB (default: the user's own)")
    ap.add_argument("--timeout", type=int, default=1800, help="seconds to wait for the indexing")
    ap.add_argument("--run-now", action="store_true", help="drain the entity queue at once, all KBs")
    args = ap.parse_args()

    with httpx.Client(base_url=BASE, timeout=120) as client:
        if args.user:
            token = call(client, "POST", "/auth/login",
                         json={"username": args.user, "password": getpass.getpass()})["token"]
            client.cookies.clear()
        elif not (token := os.environ.get("LANCY_TOKEN")):
            sys.exit("set LANCY_TOKEN or pass --user")
        client.headers["Authorization"] = f"Bearer {token}"
        # An API token has no user, so /auth/me refuses it.
        r = client.get(f"{API}/auth/me")
        admin = r.status_code == 200 and r.json()["is_admin"]
        if admin:
            call(client, "PUT", f"/admin/kbs/{args.kb}", json={"title": args.title})
            if groups := args.group or r.json()["groups"]:
                call(client, "PUT", f"/admin/kbs/{args.kb}/groups", json={"groups": groups})
            print(f"KB {args.kb}, groups: {', '.join(groups) or 'none (pass --group)'}")
        else:
            call(client, "GET", f"/kbs/{args.kb}/documents", params={"limit": 1})  # stops here without the KB
        push_master(client)
        push_documents(client, args.kb)
        wait_indexed(client, args.kb, args.timeout)
        ok = verify(client, args.kb)
        if admin:
            if args.run_now:
                call(client, "POST", "/admin/entity-queue/run-now")
            q = call(client, "GET", "/admin/entity-queue", params={"limit": 500})
            print(f"entity queue: {q['queued']}, next: {dict(Counter(j['kind'] for j in q['next'] if j['kb'] == args.kb))}"
                  f" for {args.kb}; paused: {bool(q['paused'])}, run now: {q['run_now']},"
                  f" night window: {q['night_window']}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
