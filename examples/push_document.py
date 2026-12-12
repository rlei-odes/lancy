# /// script
# requires-python = ">=3.12"
# dependencies = ["httpx==0.28.1"]
# ///
"""Push one document version into a Lancy KB through the intake API, with its
metadata, and wait until it is indexed. A starting point for a DMS connector.

    export LANCY_URL=https://lancy.example.com
    export LANCY_TOKEN=lcy_…    # an API token with the KB and the scopes documents:write, documents:read
    uv run examples/push_document.py qm-docs SOP-0042_Reinigung.pdf \\
        --doc-id SOP-0042 --revision C --version 1 \\
        --set title="Reinigung Mischer" --set document_type=SOP --set status=released \\
        --set language=de --set document_released_at=2026-03-01 --set plant.site=W1 \\
        --related SOP-0040 --delete-previous

Metadata: the fixed fields Lancy knows (title, document_class, document_type,
status, author, document_created_at and document_released_at as YYYY-MM-DD,
language, external_url) are stored on every chunk; any other key goes into
`extra` as pushed, a dotted key (`plant.site`) as a nested object. The
fields a KB offers as filters can be required by its admin: a push without
them is refused with 422 naming the missing ones (`--fields` lists them).

The DMS document ID, revision and version identify the version: pushing the
same file again changes nothing (with other metadata, only the metadata), a new revision supersedes the earlier ones
(they stay searchable on request), `--delete-previous` deletes them once this
one is indexed.
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import quote

import httpx

POLL_S = 2


def metadata_from(pairs: list[str]) -> dict:
    """key=value pairs as the metadata object; a dotted key nests."""
    metadata: dict = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            raise SystemExit(f"--set takes key=value, not {pair!r}")
        *parents, last = key.split(".")
        at = metadata
        for p in parents:
            at = at.setdefault(p, {})
        at[last] = value
    return metadata


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("kb")
    ap.add_argument("file", type=Path, nargs="?")
    ap.add_argument("--doc-id", help="the DMS document ID (default: the file name without extension)")
    ap.add_argument("--revision", default="1")
    ap.add_argument("--version", default="1")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="a metadata field; repeat")
    ap.add_argument("--related", action="append", default=[], metavar="DOC_ID", help="a linked document; repeat")
    ap.add_argument("--delete-previous", action="store_true", help="delete the document's other versions once indexed")
    ap.add_argument("--no-wait", action="store_true", help="return once the version is queued")
    ap.add_argument("--fields", action="store_true", help="list the KB's filter fields (and which are required), then stop")
    args = ap.parse_args()

    base = os.environ.get("LANCY_URL", "http://localhost:8090").rstrip("/") + "/api/v1"
    headers = {"Authorization": f"Bearer {os.environ['LANCY_TOKEN']}"}
    with httpx.Client(base_url=base, headers=headers, timeout=120) as client:
        kb = quote(args.kb, safe="")
        if args.fields:
            for f in client.get(f"/kbs/{kb}/filters").raise_for_status().json():
                print(f"{f['field']:<28} {f['kind']:<8} {'required' if f['required'] else 'optional'}")
            return
        if args.file is None:
            raise SystemExit("a file to push is needed (or --fields)")

        doc_id = args.doc_id or args.file.stem
        metadata = metadata_from(args.set) | ({"related": args.related} if args.related else {})
        q = lambda part: quote(part, safe="")  # noqa: E731
        response = client.put(
            f"/kbs/{kb}/documents/{q(doc_id)}/revisions/{q(args.revision)}/versions/{q(args.version)}",
            files={"file": (args.file.name, args.file.read_bytes())},
            data={"metadata": json.dumps(metadata, ensure_ascii=False), "delete_previous": str(args.delete_previous).lower()},
        )
        if response.status_code == 422:
            raise SystemExit(f"refused: {response.json()['detail']}")
        result = response.raise_for_status().json()
        if result["unchanged"]:
            print("metadata updated; the file is the version's already" if result["metadata_updated"]
                  else "this file and metadata are the version's already: nothing to do")
            return
        job_id = result["job_id"]
        print(f"queued: job {job_id}")
        if args.no_wait:
            return

        while True:
            job = client.get(f"/jobs/{job_id}").raise_for_status().json()
            if job["state"] in ("done", "failed", "cancelled"):
                break
            print(f"  {job['state']} {job.get('step') or ''}".rstrip())
            time.sleep(POLL_S)
        if job["state"] != "done":
            raise SystemExit(f"{job['state']}: {job.get('error') or ''}")
        version = next(v for v in client.get(f"/kbs/{kb}/documents", params={"doc_id": doc_id}).raise_for_status().json()
                       if (v["revision"], v["version"]) == (args.revision, args.version))
        state = "current" if version["current"] else version["status"]
        print(f"indexed: {version['chunks']} chunks, {state}")


if __name__ == "__main__":
    try:
        main()
    except httpx.HTTPStatusError as exc:
        sys.exit(f"{exc.response.status_code}: {exc.response.text}")
