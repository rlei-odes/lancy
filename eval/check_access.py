"""Restricted golden questions: asked by a user who may not read the KB that
holds the answer, every question must return nothing.

    LANCY_TOKEN=… python check_access.py --golden golden/dms.yaml --kb dms2-all --other-kb sds-all

LANCY_TOKEN is a session token of an account without access to `--kb`. Each
answerable question goes to the retrieval probe and the answer endpoint on
`--kb` (both must refuse it as an unknown KB, 404), and, with `--other-kb`
(a KB the account may read), to the probe there: no passage may come from a
document of the question's evidence. Exits 1 on any leak.
"""

import argparse
import os
import sys

import httpx
import yaml

BASE = os.environ.get("LANCY_NEXT_URL", "http://localhost:8090").rstrip("/") + "/api/v1"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--golden", required=True)
    ap.add_argument("--kb", required=True, help="the KB holding the answers, not readable by the account")
    ap.add_argument("--other-kb", help="a KB the account may read")
    args = ap.parse_args()
    questions = [q for q in yaml.safe_load(open(args.golden))["questions"] if not q.get("must_abstain")]
    headers = {"Authorization": f"Bearer {os.environ['LANCY_TOKEN']}"}

    with httpx.Client(base_url=BASE, headers=headers, timeout=120) as client:
        readable = {kb["name"] for kb in client.get("/auth/me").raise_for_status().json()["kbs"]}
        if args.kb in readable:
            sys.exit(f"the account may read {args.kb}: no restricted check possible")
        if args.other_kb and args.other_kb not in readable:
            sys.exit(f"the account may not read {args.other_kb}")
        leaks = {"retrieve": 0, "answer": 0, "other_kb": 0}
        by_type: dict[str, list[int]] = {}
        for q in questions:
            leaked = False
            for name, path, body in (
                ("retrieve", "/retrieve", {"query": q["question"], "kb": args.kb, "include_superseded": True}),
                ("answer", "/answer", {"question": q["question"], "kb": args.kb}),
            ):
                status = client.post(path, json=body).status_code
                if status != 404:
                    leaks[name] += 1
                    leaked = True
                    print(f"{q['id']}: {path} on {args.kb} returned {status}")
            if args.other_kb:
                evidence = {item["doc"] for group in q["evidence"] for item in group["any_of"]}
                r = client.post("/retrieve", json={"query": q["question"], "kb": args.other_kb, "top_k": 50,
                                                   "include_superseded": True}).raise_for_status()
                found = sum(1 for p in r.json()["passages"] if p["doc"] in evidence)
                if found:
                    leaks["other_kb"] += 1
                    leaked = True
                    print(f"{q['id']}: {found} evidence passages through {args.other_kb}")
            by_type.setdefault(q["type"], [0, 0])[0] += 1
            by_type[q["type"]][1] += leaked

    print(f"{len(questions)} questions; leaks: {leaks}")
    for t, (n, leaked) in sorted(by_type.items()):
        print(f"  {t:<14} {n:>4} questions, {leaked} leaked")
    sys.exit(1 if any(leaks.values()) else 0)


if __name__ == "__main__":
    main()
