"""Model server upgrade check (lancy.model_check), offline: two snapshots
built by hand, one with vectors and scores barely moved, one with a chunk's
vector turned and the reranker's order changed."""

import numpy as np

from lancy import model_check


def _snapshot(chunks: dict[str, list[float]], query: list[float], scores: dict[str, float]) -> dict:
    return {
        "kb": "dms",
        "embed": {"model": "qwen3-embedding-4b", "server": "0.19"},
        "rerank": {"model": "qwen3-reranker-4b", "server": "0.19"},
        "queries": {"dms-001": {"vector": model_check._encode(query), "candidates": list(chunks), "scores": scores}},
        "chunks": {c: model_check._encode(v) for c, v in chunks.items()},
    }


CHUNKS = {"a": [1.0, 0.0, 0.0], "b": [0.6, 0.8, 0.0], "c": [0.0, 0.6, 0.8]}
QUERY = [0.9, 0.3, 0.1]
SCORES = {"a": 0.91, "b": 0.40, "c": 0.05}


def test_vectors_that_barely_move_count_as_the_same():
    before = _snapshot(CHUNKS, QUERY, SCORES)
    nudged = {c: list(np.asarray(v) + 1e-4) for c, v in CHUNKS.items()}
    after = _snapshot(nudged, QUERY, {c: s + 0.001 for c, s in SCORES.items()})

    d = model_check.diff(before, after)

    assert d["chunk_cosine"]["below_same"] == 0 and d["chunk_cosine"]["n"] == 3
    assert d["query_cosine"]["min"] == 1.0
    assert d["dense_top1_same"] == 1 and d["dense_kendall_mean"] == 1.0
    assert d["rerank_top1_same"] == 1 and d["rerank_kendall_mean"] == 1.0
    assert d["rerank_max_drift"] == 0.001 and d["rerank_top1_moved"] == []
    assert "re-index" not in model_check._summary(d)


def test_a_turned_vector_and_a_new_top_chunk_are_reported():
    before = _snapshot(CHUNKS, QUERY, SCORES)
    turned = {**CHUNKS, "c": [0.95, 0.1, 0.0]}
    after = _snapshot(turned, QUERY, {"a": 0.30, "b": 0.85, "c": 0.05})

    d = model_check.diff(before, after)

    assert d["chunk_cosine"]["below_same"] == 1
    assert d["dense_top1_same"] == 0  # c now outranks a for the embedder
    assert d["rerank_top1_same"] == 0
    assert d["rerank_top1_moved"] == [{"question": "dms-001", "top_before": "a", "top_after": "b"}]
    assert d["rerank_kendall_mean"] < 1.0
    assert "re-index the KBs" in model_check._summary(d)
