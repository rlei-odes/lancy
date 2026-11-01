"""Lancy 0.x adapter: build an eval KB from a corpus, then record probe results.

    python run_lancy.py setup --corpus-root corpus --subset sds --name eval_sds --like wb-local
    python run_lancy.py fill --corpus-root corpus --subset sds --kb eval-sds   # retry missing files
    python run_lancy.py run --golden golden/sds.yaml --kb eval-sds [--rerank] --out runs/lancy-sds.json
    python run_lancy.py run --golden <private>/wb.yaml --kb wb-local --map-root <corpus> --out <private>/runs/x.json

Talks to the backend directly (LANCY_URL, default http://spark:8080), which needs
no auth. `setup` copies the embedding and chunking settings of the `--like` KB, so
the baseline reflects the production configuration, and leaves the new KB active.
`run` uses the Retrieval Probe: hybrid search plus optional LLM reranking, without
HyDE, query expansion or keyword extraction.
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

import httpx
import yaml

BASE = os.environ.get("LANCY_URL", "http://spark:8080").rstrip("/") + "/api/v1"

# KB settings copied from the reference KB; everything else is set here or left default.
COPIED_FIELDS = (
    "embedding_backend",
    "embedding_model",
    "embedding_ollama_host",
    "embedding_custom_base_url",
    "nomic_prefix",
    "max_file_size_mb",
    "embedding_batch_size",
    "pdf_ocr_enabled",
    "max_chunk_tokens",
)

# RAG config keys recorded with a run; never the whole config (it may hold credentials).
RECORDED_CONFIG = ("retriever_top_k", "rrf_k", "bm25_b", "reranking_candidate_pool", "llm_model", "utility_llm_model")


def setup(client: httpx.Client, args: argparse.Namespace) -> None:
    registry = client.get("/kb").raise_for_status().json()
    if any(b["name"] == args.name for b in registry["bases"].values()):
        sys.exit(f"A KB named {args.name!r} already exists; delete it or pick another name.")
    like = registry["bases"][args.like]
    body = {f: like[f] for f in COPIED_FIELDS if f in like}
    body |= {"name": args.name, "data_dirs": [], "vs_type": "chromadb"}
    kb = client.post("/kb", json=body).raise_for_status().json()
    print(f"Created KB {kb['id']} like {args.like}: {json.dumps(body)}")

    args.kb = kb["id"]
    fill(client, args)


def fill(client: httpx.Client, args: argparse.Namespace) -> None:
    """Upload every corpus file not yet ingested successfully, then activate the KB."""
    root = Path(args.corpus_root)
    files = {p.relative_to(root).as_posix(): p for p in sorted((root / args.subset).rglob("*")) if p.is_file()}
    latest = latest_events(client, args.kb)
    pending = {rel: p for rel, p in files.items() if latest.get(rel, {}).get("status") != "success"}
    print(f"{len(files) - len(pending)} of {len(files)} files already ingested.")
    if pending:
        upload(client, args.kb, pending)
    client.post(f"/kb/{args.kb}/activate").raise_for_status()
    info = client.get("/kb").raise_for_status().json()["bases"][args.kb]
    print(f"KB {args.kb} active: {info.get('chunks')} chunks from {info.get('files')} files.")


def upload(client: httpx.Client, kb_id: str, pending: dict[str, Path], attempts: int = 3) -> None:
    """Upload files and retry the ones that failed.

    Failures are read from the ingest event log: Lancy's failed-files list does not
    record crashed uploads.
    """
    for attempt in range(1, attempts + 1):
        for rel, path in pending.items():
            with path.open("rb") as fh:
                client.post(
                    f"/kb/{kb_id}/documents",
                    files={"file": (path.name, fh)},
                    data={"metadata": json.dumps({"document_id": rel, "eval_doc": rel})},
                ).raise_for_status()
        print(f"Attempt {attempt}: queued {len(pending)} files.")
        wait_idle(client)
        latest = latest_events(client, kb_id)
        pending = {rel: p for rel, p in pending.items() if latest.get(rel, {}).get("status") != "success"}
        for rel in pending:
            event = latest.get(rel, {})
            print(f"  failed {rel}: {event.get('status', 'no event')} {(event.get('error') or '')[:120]}")
        if not pending:
            return
    sys.exit(f"{len(pending)} files still failing after {attempts} attempts.")


def wait_idle(client: httpx.Client) -> None:
    while True:
        time.sleep(5)
        status = client.get("/rag/reindex-status").raise_for_status().json()
        if not status["indexing"] and status["queued"] == 0:
            return
        print(f"  {status['phase']} {status['current_file']} (queued {status['queued']})")


def latest_events(client: httpx.Client, kb_id: str) -> dict[str, dict]:
    """Most recent ingest event per document_id. The event log lives outside /api/v1."""
    url = BASE.removesuffix("/v1") + "/admin/ingest-events"
    events = client.get(url, params={"kb_id": kb_id, "days": 1, "limit": 1000}).raise_for_status().json()["events"]
    latest: dict[str, dict] = {}
    for e in sorted(events, key=lambda e: e["id"]):
        latest[e["document_id"]] = e
    return latest


def basename_map(root: Path) -> dict[str, str]:
    """File name → corpus-relative path, for KBs whose chunks carry only the file name.

    Names that occur more than once map to themselves, so they can never match a label.
    """
    paths: dict[str, list[str]] = {}
    for p in root.rglob("*"):
        if p.is_file():
            paths.setdefault(p.name, []).append(p.relative_to(root).as_posix())
    return {name: found[0] if len(found) == 1 else name for name, found in paths.items()}


def run(client: httpx.Client, args: argparse.Namespace) -> None:
    golden = yaml.safe_load(Path(args.golden).read_text())
    names = basename_map(Path(args.map_root)) if args.map_root else {}
    cfg = client.get("/rag/config").raise_for_status().json()
    results = {}
    for q in golden["questions"]:
        resp = client.post(
            "/rag/retrieve",
            json={"query": q["question"], "bm25_enabled": True, "reranking_enabled": args.rerank, "kb_id": args.kb},
        ).raise_for_status().json()
        if resp.get("reranking_skipped"):
            print(f"WARNING {q['id']}: reranking failed, pre-rerank order recorded")
        results[q["id"]] = [
            {"doc": c["metadata"].get("eval_doc") or names.get(c["metadata"].get("source_file", ""), ""), "text": c["content"]}
            for c in sorted(resp["chunks"], key=lambda c: c["final_rank"])
        ]
        print(f"{q['id']}: {len(results[q['id']])} passages")

    out = {
        "system": f"lancy-0.x{'-rerank' if args.rerank else ''}",
        "config": {"kb": args.kb, "rerank": args.rerank} | {k: cfg.get(k) for k in RECORDED_CONFIG},
        "results": results,
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(f"Wrote {args.out}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("setup")
    s.add_argument("--corpus-root", required=True)
    s.add_argument("--subset", required=True)
    s.add_argument("--name", required=True)
    s.add_argument("--like", required=True)
    f = sub.add_parser("fill")
    f.add_argument("--corpus-root", required=True)
    f.add_argument("--subset", required=True)
    f.add_argument("--kb", required=True)
    r = sub.add_parser("run")
    r.add_argument("--golden", required=True)
    r.add_argument("--kb", required=True)
    r.add_argument("--rerank", action="store_true")
    r.add_argument("--map-root", help="corpus root for KBs whose chunks carry only the file name")
    r.add_argument("--out", required=True)
    args = ap.parse_args()

    with httpx.Client(base_url=BASE, timeout=300) as client:
        {"setup": setup, "fill": fill, "run": run}[args.cmd](client, args)


if __name__ == "__main__":
    main()
