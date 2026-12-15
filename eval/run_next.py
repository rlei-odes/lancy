"""New-stack adapter: record Retrieval Probe runs for a golden set.

    python run_next.py --golden golden/dms.yaml --kb dms --out runs/next-dms-rrf.json
    python run_next.py --golden golden/dms.yaml --kb dms --pipeline lancy-minmax --out runs/next-dms-minmax.json
    python run_next.py --golden golden/dms.yaml --kb dms --rerank --out runs/next-dms-rrf-rerank.json
    python run_next.py --golden golden/dms.yaml --kb dms --documents --out runs/next-dms-documents.json

With --documents it records the document search instead: one entry per
document, best first, its text the passages found in it, so Doc@k counts
documents and R@k asks whether a document's found passages hold the quote.

Talks to the backend's probe (LANCY_NEXT_URL, default http://localhost:8090), logged in with
LANCY_TOKEN (a session token of an account that may read the KB).
Passages carry the corpus-relative `doc` the KB was ingested with, so no
filename mapping is needed. Writes the run format `score.py` reads.
"""

import argparse
import json
import os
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
    ap.add_argument("--top-k", type=int, default=20)
    ap.add_argument("--pipeline", default="lancy-rrf", choices=["lancy-rrf", "lancy-minmax"])
    ap.add_argument("--rerank", action="store_true", help="cross-encoder over the hybrid candidates")
    ap.add_argument("--rerank-candidates", type=int, help="hybrid candidates for the reranker (default: server's)")
    ap.add_argument("--title-boost", type=float, help="document-title weight in keyword search (default: server's)")
    ap.add_argument("--label", default="", help="appended to the system name, e.g. the embedder")
    ap.add_argument("--documents", action="store_true", help="the document search instead of the probe")
    ap.add_argument("--pool", type=int, help="with --documents: passages ranked (default: server's)")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    golden = yaml.safe_load(Path(args.golden).read_text())
    results = {}
    timings = {}
    with httpx.Client(base_url=BASE, headers=HEADERS, timeout=120) as client:
        for q in golden["questions"]:
            if args.documents:
                resp = client.post(
                    "/search/documents", json={"query": q["question"], "kb": args.kb, "pool": args.pool},
                ).raise_for_status().json()
                results[q["id"]] = [{"doc": d["doc"], "text": "\n\n".join(p["text"] for p in d["passages"]),
                                     "also_in": [o["doc"] for p in d["passages"] for o in p.get("also_in", [])]}
                                    for d in resp["documents"]]
                timings[q["id"]] = resp["timings_ms"]
                print(f"{q['id']}: {len(results[q['id']])} documents")
                continue
            resp = client.post(
                "/retrieve",
                json={"query": q["question"], "kb": args.kb, "top_k": args.top_k, "search_pipeline": args.pipeline,
                      "rerank": args.rerank, "title_boost": args.title_boost,
                      "rerank_candidates": args.rerank_candidates},
            ).raise_for_status().json()
            results[q["id"]] = [{"doc": p["doc"], "text": p["text"], "also_in": [o["doc"] for o in p.get("also_in", [])]}
                                for p in resp["passages"]]
            timings[q["id"]] = resp["timings_ms"]
            print(f"{q['id']}: {len(results[q['id']])} passages")

    out = {
        "system": (f"lancy-documents{f'-pool{args.pool}' if args.pool else ''}" if args.documents else
                   f"lancy-{args.pipeline.removeprefix('lancy-')}{'-rerank' if args.rerank else ''}")
        + (f"-{args.label}" if args.label else ""),
        "config": {"kb": args.kb, "top_k": args.top_k, "search_pipeline": args.pipeline, "rerank": args.rerank,
                   "title_boost": args.title_boost, "rerank_candidates": args.rerank_candidates},
        "results": results,
        "timings_ms": timings,
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(f"Wrote {args.out}")
    for step in ("embed", "search", "rerank"):
        values = [t[step] for t in timings.values()]
        print(f"{step} ms: median {median(values):.0f}, p95 {quantiles(values, n=20)[-1]:.0f}")


if __name__ == "__main__":
    main()
