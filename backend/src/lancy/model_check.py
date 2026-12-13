"""Model server upgrade check: what a new vLLM image (or model revision)
changes in the embedder's vectors and the reranker's scores, before the
index is trusted with it.

    python -m lancy.model_check snapshot <kb> <golden.yaml>... --out before.json
    (swap the image of vllm-embed and vllm-rerank)
    python -m lancy.model_check snapshot <kb> <golden.yaml>... --out after.json
    python -m lancy.model_check diff before.json after.json

A snapshot takes the golden questions and, per question, the KB's best
chunks by keyword search alone (no model involved, so both snapshots see
the same chunks while the index is unchanged). It keeps the query vectors,
the chunk vectors (embedded as the ingest embeds them) and the reranker's
scores. The diff compares them: cosine between old and new vector per
query and chunk, whether the embedder still ranks a question's chunks the
same, and the reranker's score drift and order.

The index's vectors came from the old embedder; queries embedded by the new
one are compared against them. With the chunks' cosine at 0.999 or above,
old and new vectors are interchangeable and the index stays; below,
re-index the KBs (`POST /kbs/{kb}/reindex` with `everything`). A snapshot keeps
vectors and chunk IDs, no text, but vectors say something about the text:
keep snapshots of private documents with them.
"""

import argparse
import asyncio
import base64
import json
from pathlib import Path

import httpx
import numpy as np
import yaml
from haystack import Document

from lancy import embedding, ranking, search
from lancy.config import settings

# Chunks per question, by keyword search.
CANDIDATES = 10
# Old and new vectors at or above this cosine are interchangeable.
SAME_VECTOR = 0.999


def _encode(vector: list[float]) -> str:
    return base64.b64encode(np.asarray(vector, dtype=np.float32).tobytes()).decode()


def _decode(text: str) -> np.ndarray:
    return np.frombuffer(base64.b64decode(text), dtype=np.float32)


async def _server_version(base_url: str) -> str | None:
    """The vLLM version a model server reports, if it does."""
    root = base_url.split("/v1")[0]
    try:
        async with httpx.AsyncClient(timeout=10) as http:
            response = await http.get(f"{root}/version")
            response.raise_for_status()
            return response.json().get("version")
    except httpx.HTTPError:  # optional: the comparison does not depend on it
        return None


async def _candidates(os_client, kb: str, question: str) -> list[Document]:
    response = await os_client.search(index=settings().index, body={
        "size": CANDIDATES,
        "_source": {"excludes": search.HIDDEN},
        "query": {"bool": {
            "must": {"multi_match": {"query": question, "type": "cross_fields",
                                     "fields": [*search._fields("content"), *search._fields("doc_title")]}},
            "filter": [{"term": {"kb": kb}}],
        }},
    })
    return search._documents(response)


async def snapshot(kb: str, golden: list[Path]) -> dict:
    s = settings()
    questions = [(q["id"], q["question"]) for path in golden for q in yaml.safe_load(path.read_text())["questions"]]
    os_client = search.client()
    try:
        candidates = {qid: await _candidates(os_client, kb, text) for qid, text in questions}
    finally:
        await os_client.close()

    query_embedder = embedding.query_embedder()
    queries: dict[str, dict] = {}
    for qid, text in questions:
        vector = (await query_embedder.run_async(text=text))["embedding"]
        queries[qid] = {"vector": _encode(vector), "candidates": [d.id for d in candidates[qid]]}

    unique = {d.id: d for docs in candidates.values() for d in docs}
    embedded = (await embedding.document_embedder().run_async(documents=list(unique.values())))["documents"]
    chunks = {d.id: _encode(d.embedding) for d in embedded}

    ranker = ranking.ranker()
    try:
        for qid, text in questions:
            ranked = await ranker.rerank(text, candidates[qid], len(candidates[qid]), s.rerank_instruction)
            queries[qid]["scores"] = {d.id: d.score for d in ranked}
    finally:
        await ranker.aclose()

    return {
        "kb": kb,
        "embed": {"model": s.embed_model, "server": await _server_version(s.embed_base_url)},
        "rerank": {"model": s.rerank_model, "server": await _server_version(s.rerank_url)},
        "queries": queries,
        "chunks": chunks,
    }


def _cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)))


def _spread(values: list[float]) -> dict:
    if not values:
        return {}
    v = np.asarray(values)
    return {"min": round(float(v.min()), 6), "p1": round(float(np.percentile(v, 1)), 6),
            "mean": round(float(v.mean()), 6), "below_same": int((v < SAME_VECTOR).sum()), "n": len(values)}


def _kendall(a: list[float], b: list[float]) -> float:
    """Kendall's tau between two scorings of the same items (1: same order)."""
    pairs = [(i, j) for i in range(len(a)) for j in range(i + 1, len(a))]
    if not pairs:
        return 1.0
    agree = sum(np.sign(a[i] - a[j]) * np.sign(b[i] - b[j]) for i, j in pairs)
    return float(agree / len(pairs))


def diff(before: dict, after: dict) -> dict:
    """Vector and score changes between two snapshots, over the questions
    and chunks both have."""
    chunk_ids = sorted(before["chunks"].keys() & after["chunks"].keys())
    old_chunks = {c: _decode(before["chunks"][c]) for c in chunk_ids}
    new_chunks = {c: _decode(after["chunks"][c]) for c in chunk_ids}
    query_ids = sorted(before["queries"].keys() & after["queries"].keys())

    query_cos, dense_top1, dense_tau, rerank_top1, rerank_tau, drift = [], 0, [], 0, [], []
    moved: list[dict] = []
    for qid in query_ids:
        b, a = before["queries"][qid], after["queries"][qid]
        old_q, new_q = _decode(b["vector"]), _decode(a["vector"])
        query_cos.append(_cosine(old_q, new_q))
        ids = [c for c in b["candidates"] if c in a["candidates"] and c in old_chunks]
        if not ids:
            continue
        old_dense = [_cosine(old_q, old_chunks[c]) for c in ids]
        new_dense = [_cosine(new_q, new_chunks[c]) for c in ids]
        dense_top1 += int(np.argmax(old_dense) == np.argmax(new_dense))
        dense_tau.append(_kendall(old_dense, new_dense))
        old_score = [b["scores"][c] for c in ids]
        new_score = [a["scores"][c] for c in ids]
        same_top = int(np.argmax(old_score) == np.argmax(new_score))
        rerank_top1 += same_top
        rerank_tau.append(_kendall(old_score, new_score))
        drift.append(max(abs(x - y) for x, y in zip(old_score, new_score)))
        if not same_top:
            moved.append({"question": qid, "top_before": ids[int(np.argmax(old_score))],
                          "top_after": ids[int(np.argmax(new_score))]})

    compared = len(dense_tau)
    return {
        "kb": [before["kb"], after["kb"]],
        "embed": [before["embed"], after["embed"]],
        "rerank": [before["rerank"], after["rerank"]],
        "query_cosine": _spread(query_cos),
        "chunk_cosine": _spread([_cosine(old_chunks[c], new_chunks[c]) for c in chunk_ids]),
        "questions": compared,
        "dense_top1_same": dense_top1,
        "dense_kendall_mean": round(float(np.mean(dense_tau)), 4) if dense_tau else None,
        "rerank_top1_same": rerank_top1,
        "rerank_kendall_mean": round(float(np.mean(rerank_tau)), 4) if rerank_tau else None,
        "rerank_max_drift": round(max(drift), 4) if drift else None,
        "rerank_top1_moved": moved,
    }


def _summary(d: dict) -> str:
    def server(pair: list[dict]) -> str:
        return f"{pair[0]['model']} on vLLM {pair[0]['server']} → {pair[1]['model']} on vLLM {pair[1]['server']}"

    q, c = d["query_cosine"], d["chunk_cosine"]
    lines = [
        f"embedder: {server(d['embed'])}",
        f"reranker: {server(d['rerank'])}",
        f"query vectors: cosine min {q.get('min')}, p1 {q.get('p1')}, mean {q.get('mean')}; "
        f"{q.get('below_same')} of {q.get('n')} below {SAME_VECTOR}",
        f"chunk vectors: cosine min {c.get('min')}, p1 {c.get('p1')}, mean {c.get('mean')}; "
        f"{c.get('below_same')} of {c.get('n')} below {SAME_VECTOR}",
        f"embedder order of each question's chunks: top 1 same in {d['dense_top1_same']} of {d['questions']}, "
        f"Kendall tau mean {d['dense_kendall_mean']}",
        f"reranker: top 1 same in {d['rerank_top1_same']} of {d['questions']}, Kendall tau mean "
        f"{d['rerank_kendall_mean']}, largest score change {d['rerank_max_drift']}",
    ]
    lines += [f"  {m['question']}: top chunk {m['top_before']} → {m['top_after']}" for m in d["rerank_top1_moved"]]
    if c.get("below_same"):
        lines.append("chunk vectors changed: re-index the KBs before relying on the new embedder")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Model server upgrade check: embed and rerank a fixed sample, compare two runs")
    sub = parser.add_subparsers(dest="command", required=True)
    snap = sub.add_parser("snapshot", help="embed and rerank the golden questions' keyword candidates")
    snap.add_argument("kb")
    snap.add_argument("golden", type=Path, nargs="+")
    snap.add_argument("--out", type=Path, required=True)
    cmp = sub.add_parser("diff", help="what changed between two snapshots")
    cmp.add_argument("before", type=Path)
    cmp.add_argument("after", type=Path)
    cmp.add_argument("--out", type=Path, help="the full comparison as JSON")
    args = parser.parse_args()
    match args.command:
        case "snapshot":
            result = asyncio.run(snapshot(args.kb, args.golden))
            args.out.write_text(json.dumps(result))
            print(f"{len(result['queries'])} questions, {len(result['chunks'])} chunks; "
                  f"embedder on vLLM {result['embed']['server']}, reranker on vLLM {result['rerank']['server']}")
        case "diff":
            d = diff(json.loads(args.before.read_text()), json.loads(args.after.read_text()))
            if args.out:
                args.out.write_text(json.dumps(d, indent=1))
            print(_summary(d))


if __name__ == "__main__":
    main()
