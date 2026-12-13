"""Push the DMS corpus through Lancy's intake, as a DMS would: one push per
document with its DMS number, revision and metadata from the manifest.

    LANCY_TOKEN=… python push_dms.py --kb dms-intake
    LANCY_TOKEN=… python push_dms.py --kb sds --manifest corpus/sds.manifest.yaml

LANCY_TOKEN is the KB's service token or an admin's session token; the KB must
be registered. Version is always "1" (the manifest has revisions only).
Superseded revisions are pushed like current ones: Lancy decides the current
version from the revision order. Waits until every job has ended and prints
the failures.
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import quote

import httpx
import yaml

BASE = os.environ.get("LANCY_NEXT_URL", "http://localhost:8090").rstrip("/") + "/api/v1"
CORPUS = Path(__file__).parent / "corpus"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kb", required=True)
    ap.add_argument("--manifest", default=str(CORPUS / "dms.manifest.yaml"))
    args = ap.parse_args()
    documents = yaml.safe_load(Path(args.manifest).read_text())["documents"]
    headers = {"Authorization": f"Bearer {os.environ['LANCY_TOKEN']}"}

    jobs = {}
    with httpx.Client(base_url=BASE, headers=headers, timeout=120) as client:
        for d in documents:
            metadata = {"title": d["title"], "document_type": d["doc_type"], "status": d["status"],
                        "language": d["lang"], "document_released_at": d["date"]}
            path = CORPUS / d["doc"]
            # A corpus without DMS numbers (sds): the file name, revision 1.
            doc_no, revision = d.get("doc_no", path.stem), str(d.get("revision", "1"))
            url = f"/kbs/{args.kb}/documents/{quote(doc_no, safe='')}/revisions/{quote(revision, safe='')}/versions/1"
            r = client.put(url, files={"file": (path.name, path.read_bytes())},
                           data={"metadata": json.dumps(metadata, ensure_ascii=False)}).raise_for_status()
            if r.json()["job_id"]:
                jobs[r.json()["job_id"]] = d["doc"]
        print(f"{len(documents)} pushed, {len(jobs)} jobs")
        failed = 0
        while jobs:
            for job_id, doc in list(jobs.items()):
                job = client.get(f"/jobs/{job_id}").raise_for_status().json()
                if job["state"] in ("done", "failed", "cancelled"):
                    del jobs[job_id]
                    if job["state"] != "done":
                        failed += 1
                        print(f"{doc}: {job['state']} {job['error']}")
            time.sleep(2)
        versions = client.get(f"/kbs/{args.kb}/documents").raise_for_status().json()
    current = sum(v["current"] for v in versions)
    print(f"{len(versions)} versions, {current} current, {failed} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
