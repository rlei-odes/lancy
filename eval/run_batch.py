"""Record batch analysis runs for the batch golden set: each set's questions
put to each of its documents, on the set's KB, through
`POST /api/v1/kbs/{kb}/analyze`.

    python run_batch.py --golden golden/batch.yaml --out runs/batch-base-r1.json

Talks to the backend (LANCY_NEXT_URL, default http://localhost:8090), logged
in with LANCY_TOKEN. Writes the run format `score_batch.py` reads.
"""

import argparse
import json
import os
from pathlib import Path

import httpx
import yaml

BASE = os.environ.get("LANCY_NEXT_URL", "http://localhost:8090").rstrip("/") + "/api/v1"
HEADERS = {"Authorization": f"Bearer {os.environ['LANCY_TOKEN']}"} if "LANCY_TOKEN" in os.environ else {}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--golden", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    golden = yaml.safe_load(Path(args.golden).read_text())
    results: dict[str, dict] = {}
    with httpx.Client(base_url=BASE, headers=HEADERS, timeout=600) as client:
        for s in golden["sets"]:
            questions = [{"question": q["question"], "type": q["type"], "choices": q.get("choices", [])}
                         for q in s["questions"]]
            for d in s["documents"]:
                r = client.post(f"/kbs/{s['kb']}/analyze", json={"doc": d["doc"], "questions": questions})
                r.raise_for_status()
                out = r.json()
                results.setdefault(s["name"], {})[d["doc"]] = {
                    "status": out["status"], "tokens": out["tokens"], "parts": out["parts"], "ms": out["ms"],
                    "answers": {q["id"]: a for q, a in zip(s["questions"], out["answers"])},
                }
                print(f"{s['name']} {Path(d['doc']).name}: {out['status']}, {out['ms'] / 1000:.1f}s", flush=True)
    Path(args.out).write_text(json.dumps({"results": results}, ensure_ascii=False,
                                         indent=1))
    print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
