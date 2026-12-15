"""Record answers of the new stack for a golden set.

    python run_answers.py --golden golden/dms.yaml --kb dms --out runs/answers-dms.json
    python run_answers.py --golden golden/dms-followups.yaml --kb dms --conversations --out runs/answers-dmsf.json
    python run_answers.py --golden golden/sds.yaml --kb sds --scope --out runs/answers-sds-scope.json

Talks to the backend's answer endpoint (LANCY_NEXT_URL, default
http://localhost:8090), logged in with LANCY_TOKEN. Writes every response
whole; `score_answers.py` reads the file. With --conversations every question
is a turn of a conversation, as in the chat: a question with `follows` in the
conversation of the question it names, any other in a new one. With --scope
every question is asked in a conversation scoped to the documents its
evidence names (at most 10; lancy.scope), read whole or searched as the
backend decides; a question without evidence (`must_abstain`) is skipped.
"""

import argparse
import json
import os
import sys
from pathlib import Path
from statistics import median, quantiles

import httpx
import yaml

BASE = os.environ.get("LANCY_NEXT_URL", "http://localhost:8090").rstrip("/") + "/api/v1"
HEADERS = {"Authorization": f"Bearer {os.environ['LANCY_TOKEN']}"} if "LANCY_TOKEN" in os.environ else {}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--golden", required=True)
    ap.add_argument("--kb", required=True)
    ap.add_argument("--label", default="", help="appended to the system name")
    ap.add_argument("--out", required=True)
    ap.add_argument("--types", help="only these question types, comma-separated")
    ap.add_argument("--include-superseded", action="store_true", help="answer from superseded versions too")
    ap.add_argument("--agent", action="store_true", help="the LLM may search again (agent loop)")
    ap.add_argument("--conversations", action="store_true",
                    help="ask as conversation turns; a question with `follows` continues that question's conversation")
    ap.add_argument("--scope", action="store_true",
                    help="ask each question scoped to the documents its evidence names (a document scope)")
    ap.add_argument("--manifest", help="map pushed documents back to corpus paths by file name (a KB from push_dms.py)")
    args = ap.parse_args()

    golden = yaml.safe_load(Path(args.golden).read_text())
    types = set(args.types.split(",")) if args.types else None
    by_name = {}
    if args.manifest:
        by_name = {Path(d["doc"]).name: d["doc"] for d in yaml.safe_load(Path(args.manifest).read_text())["documents"]}
    results = {}
    # A question whose answer failed on the server (HTTP 5xx: the LLM ran out of tokens, a
    # timeout): named in the run and left unscored, so the run goes on.
    failed: dict[str, str] = {}
    conversation_of: dict[str, str] = {}  # question ID → its conversation
    # A connection per request: after an answer fails, the server closes the connection, and the
    # next request on it was reset (a whole run lost).
    with httpx.Client(base_url=BASE, headers=HEADERS | {"Connection": "close"}, timeout=900) as client:
        for q in golden["questions"]:
            if types and q["type"] not in types:
                continue
            body = {"question": q["question"], "include_superseded": args.include_superseded, "agent": args.agent}
            if args.scope:
                documents = list(dict.fromkeys(d["doc"] for group in q.get("evidence") or [] for d in group["any_of"]))[:10]
                if not documents:
                    continue
                conversation = client.post("/conversations", json={"kb": args.kb, "documents": documents}
                                           ).raise_for_status().json()["id"]
                r = client.post(f"/conversations/{conversation}/answer", json=body)
            elif args.conversations:
                conversation = conversation_of.get(q["follows"]) if "follows" in q else None
                if "follows" in q and conversation is None:
                    sys.exit(f"{q['id']} follows {q['follows']}, which was not asked before it")
                if conversation is None:
                    conversation = client.post("/conversations", json={"kb": args.kb}).raise_for_status().json()["id"]
                conversation_of[q["id"]] = conversation
                r = client.post(f"/conversations/{conversation}/answer", json=body)
            else:
                r = client.post("/answer", json=body | {"kb": args.kb})
            if r.is_server_error:
                failed[q["id"]] = f"HTTP {r.status_code}"
                print(f"{q['id']}: failed, HTTP {r.status_code}", flush=True)
                continue
            resp = r.raise_for_status().json()
            for source in resp["sources"]:
                # A pushed document's path is DMS ID/revision/version/file name.
                source["doc"] = by_name.get(Path(source["doc"]).name, source["doc"])
            results[q["id"]] = resp
            print(f"{q['id']}: {resp['status']}, {len(resp['claims'])} claims, {len(resp['steps']) - 1} agent searches, "
                  f"{resp['timings_ms']['generate'] / 1000:.1f}s{', read ' + resp['reading'] if resp.get('reading') else ''}",
                  flush=True)

    first = next(iter(results.values()))
    out = {
        "system": f"lancy-answer{'-' + args.label if args.label else ''}",
        "config": {"kb": args.kb, "model": first["model"], "prompt_version": first["prompt_version"],
                   "include_superseded": args.include_superseded, "agent": args.agent,
                   "conversations": args.conversations, "scope": args.scope},
        "results": results,
        "failed": failed,
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(f"Wrote {args.out}")
    values = [r["timings_ms"]["generate"] for r in results.values()]
    print(f"generate ms: median {median(values):.0f}, p95 {quantiles(values, n=20)[-1]:.0f}")


if __name__ == "__main__":
    main()
