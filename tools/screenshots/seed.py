"""Fill the demo instance (demo.sh) with what the screenshots show: two
knowledge bases on the synthetic corpora, pushed through the intake as a DMS
does; their filters and an API token; Anna's conversations in English, single
questions and follow-up chains (from eval/golden/dms-followups.yaml where it
has them in English), each answered in full before the next is asked, and
Ben's one question in German; two batch analyses; a third knowledge base with
master data and ERP events from synthetic_entities_dataset/, for the object
timeline. Writes out/demo/seed.json with the IDs the screenshot script opens.

    DEMO_PASSWORD=… ../../backend/.venv/bin/python seed.py

DEMO_PASSWORD is the LDAP test directory's password (deploy/dev/ldap-test):
Anna Muster (anna, group qm) asks, Carla Admin (carla, lancy-admins) sets up,
Ben Beispiel (ben, hr: the safety data sheets only) asks in German.
Run on an empty demo (./demo.sh reset, ./demo.sh start); run again, it adds
nothing that is there already.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import yaml

HERE = Path(__file__).parent
REPO = HERE.parent.parent
EVAL = REPO / "eval"
BASE = os.environ.get("DEMO_API", "http://localhost:8091")
GROUP = "cn={},ou=groups,dc=lancy,dc=test"

KBS = {
    "dms": {"title": "Machine documentation", "groups": ["qm"], "manifest": "dms.manifest.yaml",
            "filters": ["document_type", "document_released_at", "language"]},
    "sds": {"title": "Safety data sheets", "groups": ["qm", "hr"], "manifest": "sds.manifest.yaml",
            "filters": ["document_type", "language"]},
}

# The object timeline's knowledge base. The dataset's ERP events stop at the return; these carry
# the story of M47119 on as its documents tell it (the pilot delivered after the first-article
# inspection, 38 parts replaced free of charge), with the invoices the sales figures come from.
OBJECTS = {"kb": "parts", "title": "Parts and projects", "groups": ["qm"]}
ERP_EVENTS = [  # day, category, number, text, pieces, CHF, what it refers to
    ("2024-06-24", "delivery", "DN-2024-0988", "50 pcs of M47119 delivered to Helvetia MedTech AG", 50, None, "SO-2023-70112"),
    ("2024-06-27", "invoice", "INV-2024-0988", "Pilot order of M47119", None, 24500, "SO-2023-70112"),
    ("2025-07-07", "invoice", "INV-2025-1187", "200 pcs of M47119", None, 88000, "SO-2025-88412"),
    ("2025-08-04", "complaint", "CPL-2025-019", "Leakage at the valve bore reported by Helvetia MedTech AG", 38, None, "SO-2025-88412"),
    ("2025-09-22", "credit_note", "CN-2025-0077", "Incoming inspection at the customer for RMA-2025-019", None, 1900, "SO-2025-88412"),
    ("2026-02-19", "delivery", "DN-2026-0214", "38 pcs of M47119 delivered as free replacement", 38, None, "SO-2025-88412"),
    ("2026-04-14", "sales_order", "SO-2026-91530", "220 pcs of M47119 ordered by Helvetia MedTech AG", 220, 99000, None),
    ("2026-06-08", "production_batch", "B-2026-033", "224 pcs of M47119 started, bore measured 100 % after coating", 224, None, "SO-2026-91530"),
    ("2026-07-02", "delivery", "DN-2026-1093", "220 pcs of M47119 delivered to Helvetia MedTech AG", 220, None, "SO-2026-91530"),
    ("2026-07-06", "invoice", "INV-2026-1093", "220 pcs of M47119", None, 99000, "SO-2026-91530"),
]

CHAINS: dict[str, list[str]] = {}  # dmsf-01 → its questions in order
for q in yaml.safe_load((EVAL / "golden/dms-followups.yaml").read_text())["questions"]:
    CHAINS.setdefault(q["id"].rsplit("-", 1)[0], []).append(q["question"])

# The questions, oldest first: the last is the newest conversation, the one the chat
# screenshot shows. Anna asks in English (the website's language); a list is a follow-up chain,
# from the golden set where it has one in English. Ben asks one question in German, for the
# German interface's screenshot.
CONVERSATIONS = [
    {"name": "table", "kb": "dms",
     "turns": ["What tightening torque does KN-100 give for an M10 A4-80 screw with a lubricated thread?"]},
    {"name": "sds", "kb": "sds", "turns": ["Which products are dangerous goods of class 3 in transport?"]},
    {"name": "insufficient", "kb": "dms", "turns": ["What is the warranty period for the KS 350?"]},
    {"name": "filtered", "kb": "dms", "filters": {"document_type": ["8D-Bericht"]},
     "turns": ["Which immediate actions were taken after the oil leak on the KM 200?"]},
    {"name": "seal-lindenhof", "kb": "dms", "turns": [
        "Which supplier delivered the faulty seal behind the oil leak at Grossbäckerei Lindenhof, and which material should it have been?",
        "How many seals from that batch had already been fitted to machines?",
        "Can the supplier keep delivering?",
        "Which instrument measures the density of these seals at goods-in, and when is it next calibrated?",
    ]},
    {"name": "agent", "kb": "dms", "agent": True, "turns": ["Which complaints are still open at the end of October 2026?"]},
    {"name": "superseded", "kb": "dms", "include_superseded": True,
     "turns": ["How often must the blade edge of the KS 350 be inspected?"]},
    {"name": "software-wendel", "kb": "dms", "turns": CHAINS["dmsf-05"]},
    {"name": "blade-valcerro", "kb": "dms", "turns": CHAINS["dmsf-03"]},
    {"name": "belt-grossmann", "kb": "dms", "turns": CHAINS["dmsf-01"]},
    {"name": "german", "user": "ben", "kb": "sds",
     "turns": ["Welche Schutzhandschuhe sind beim FettEx Industrie-Entfetter vorgeschrieben?"]},
]

QUESTION_SET = {
    "name": "8D review",
    "questions": [
        {"question": "Which customer filed the complaint?", "type": "text"},
        {"question": "Which machine is affected?", "type": "choice", "choices": ["KS 350", "KM 200", "KB 600", "KD 40"]},
        {"question": "What is the root cause?", "type": "text"},
        {"question": "Is the root cause confirmed?", "type": "boolean"},
    ],
}
DIRECT = "Summarise the document in three bullet points for the weekly quality meeting."


def login(username: str) -> httpx.Client:
    r = httpx.post(f"{BASE}/api/v1/auth/login", json={"username": username, "password": os.environ["DEMO_PASSWORD"]})
    r.raise_for_status()
    token = r.json()["token"]
    return httpx.Client(base_url=f"{BASE}/api/v1", headers={"Authorization": f"Bearer {token}"}, timeout=900)


def set_up(admin: httpx.Client, token: str) -> None:
    """KBs with their groups, the documents pushed, the filters, an API token."""
    for kb, spec in KBS.items():
        admin.put(f"/admin/kbs/{kb}", json={"title": spec["title"]}).raise_for_status()
        admin.put(f"/admin/kbs/{kb}/groups", json={"groups": [GROUP.format(g) for g in spec["groups"]]}).raise_for_status()
        subprocess.run([sys.executable, "push_dms.py", "--kb", kb, "--manifest", f"corpus/{spec['manifest']}"],
                       cwd=EVAL, check=True, env=os.environ | {"LANCY_NEXT_URL": BASE, "LANCY_TOKEN": token})
        admin.put(f"/admin/kbs/{kb}/filters", json={"filters": [{"field": f} for f in spec["filters"]]}).raise_for_status()
    if not any(t["label"] == "DMS connector" for t in admin.get("/admin/tokens").raise_for_status().json()):
        admin.post("/admin/tokens", json={"label": "DMS connector", "kbs": list(KBS),
                                          "scopes": ["documents:write", "documents:read"]}).raise_for_status()


def converse(anna: httpx.Client, c: dict) -> str:
    """One conversation, each turn answered before the next is asked; its ID."""
    conversation = anna.post("/conversations", json={"kb": c["kb"], "filters": c.get("filters", {})}).raise_for_status().json()
    for question in c["turns"]:
        body = {"question": question, "agent": c.get("agent", False), "include_superseded": c.get("include_superseded", False)}
        started = time.monotonic()
        r = anna.post(f"/conversations/{conversation['id']}/answer", json=body)
        if r.is_server_error:
            # A failed answer (the LLM ran out of tokens, a timeout) stays in the conversation
            # as a failed turn: the conversation is hidden and asked again.
            anna.delete(f"/conversations/{conversation['id']}").raise_for_status()
            raise RuntimeError(f"{c['name']}: answer failed ({r.status_code})")
        answer = r.raise_for_status().json()
        print(f"{c['name']}: {answer['status']}, {len(answer['claims'])} claims, {time.monotonic() - started:.0f} s", flush=True)
    return conversation["id"]


def ask(users: dict[str, httpx.Client]) -> dict[str, str]:
    """The conversations, oldest first; those of an earlier, interrupted run hidden first."""
    for client in users.values():
        for old in client.get("/conversations").raise_for_status().json():
            client.delete(f"/conversations/{old['id']}").raise_for_status()
    ids = {}
    for c in CONVERSATIONS:
        for attempt in range(3):
            try:
                ids[c["name"]] = converse(users[c.get("user", "anna")], c)
                break
            except RuntimeError as exc:
                print(f"{exc}, attempt {attempt + 1} of 3", flush=True)
        else:
            sys.exit(f"{c['name']}: no answer after three attempts")
    return ids


def analyse(anna: httpx.Client) -> dict[str, str]:
    """The 8D reports under a saved question set, three SOPs in direct mode; waits for both."""
    def find(name: str) -> list[str]:
        """The current documents with `name` in their file name, as the batch page finds them."""
        found = anna.get("/kbs/dms/chunk-documents", params={"name": name, "limit": 50}).raise_for_status().json()
        return sorted(d["doc"] for d in found["documents"] if not d["superseded"] and not d["invalid"])

    reports = find("8D-")
    sops = find("SOP-")[:3]
    anna.put(f"/batch/question-sets/{QUESTION_SET['name']}", json={"questions": QUESTION_SET["questions"]}).raise_for_status()
    jobs = {
        "batch-direct": anna.post("/batch/jobs", json={"kb": "dms", "title": "SOP summaries", "instruction": DIRECT,
                                                       "docs": sops}).raise_for_status().json()["id"],
        "batch": anna.post("/batch/jobs", json={"kb": "dms", "title": "8D reports 2026", "questions": QUESTION_SET["questions"],
                                                "docs": reports}).raise_for_status().json()["id"],
    }
    for name, job_id in jobs.items():
        while (job := anna.get(f"/batch/jobs/{job_id}").raise_for_status().json())["status"] == "running":
            time.sleep(5)
        print(f"{name}: {job['status']}, {job['counts']}", flush=True)
    return jobs


def add_objects(admin: httpx.Client, token: str) -> None:
    """The third knowledge base with its objects, ERP events and documents, sales figures shown,
    the facts and context briefs written now instead of overnight, in English."""
    admin.put("/admin/entity-settings", json={"sales_figures": True}).raise_for_status()
    window = admin.get("/admin/night-window").raise_for_status().json()
    admin.put("/admin/night-window", json=window | {"brief_language": "en"}).raise_for_status()
    subprocess.run([sys.executable, "push_entities.py", "--kb", OBJECTS["kb"], "--title", OBJECTS["title"],
                    *(a for g in OBJECTS["groups"] for a in ("--group", GROUP.format(g)))],
                   cwd=EVAL, check=True, env=os.environ | {"LANCY_NEXT_URL": BASE, "LANCY_TOKEN": token})
    admin.post("/entity-events/bulk", json={"items": [
        {"external_id": number, "event_date": day, "category": category, "summary": text,
         "quantity": pieces, "unit": "pcs" if pieces else None, "value": value, "currency": "CHF" if value else None,
         "entities": [{"type": "project", "key": "M47119"}, {"type": "customer", "key": "C-1040"}],
         "references": [{"ref": number, "ref_type": category},
                        *([{"ref": order, "ref_type": "sales_order"}] if order else [])]}
        for day, category, number, text, pieces, value, order in ERP_EVENTS
    ]}).raise_for_status()
    admin.post(f"/admin/kbs/{OBJECTS['kb']}/entities/summarize").raise_for_status()
    admin.post("/admin/entity-queue/run-now").raise_for_status()
    while any((queue := admin.get("/admin/entity-queue").raise_for_status().json())["queued"].values()) or queue["running"]:
        time.sleep(5)
    if failed := admin.get("/admin/entity-queue", params={"finished": "failed"}).raise_for_status().json()["finished"]:
        sys.exit(f"{len(failed)} entity jobs failed: {failed[0]}")
    print(f"{OBJECTS['kb']}: objects, events and briefs ready", flush=True)


def main() -> None:
    out = HERE / "out/demo/seed.json"
    seeded = json.loads(out.read_text()) if out.exists() else {}
    admin = login("carla")
    set_up(admin, admin.headers["Authorization"].removeprefix("Bearer "))
    anna = login("anna")
    if "conversations" not in seeded:
        seeded["conversations"] = ask({"anna": anna, "ben": login("ben")})
        out.write_text(json.dumps(seeded, indent=1))
    if "jobs" not in seeded:
        seeded["jobs"] = analyse(anna)
        out.write_text(json.dumps(seeded, indent=1))
    # Last, so the statistics and conversations above are on the two document corpora.
    if "objects" not in seeded:
        add_objects(admin, admin.headers["Authorization"].removeprefix("Bearer "))
        seeded["objects"] = OBJECTS["kb"]
        out.write_text(json.dumps(seeded, indent=1))
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
