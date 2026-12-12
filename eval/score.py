"""Score a retrieval run against a golden set.

Usage: python score.py <golden.yaml> <run.json> [<run.json> ...] [--k 5,10,20]

A run is system-agnostic JSON:
    {"system": "...", "config": {...},
     "results": {"<question id>": [{"doc": "<corpus-relative path>", "text": "...",
                                     "also_in": ["<other path>", ...]}, ...]}}
`also_in` (optional): documents with the same passage, which search shows once
(one file under several names); the passage counts for each of them.
with passages in rank order. Metrics are defined in docs/eval-plan.md.
"""

import argparse
import json
import math
import sys
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

import yaml


# Markup parsers add around cell and heading text (markdown tables, emphasis, headings).
_MARKUP = str.maketrans("", "", "|*#`")
# Dash and quotation mark variants parsers substitute for one another
# (en dash or „…“ in the PDF, hyphen or "…" in the output).
_VARIANTS = str.maketrans(
    {c: "-" for c in "‐‑‒–—―−"}
    | {c: '"' for c in "“”„‟«»"}
    | {c: "'" for c in "‘’‚‛‹›"}
)


def normalize(text: str) -> str:
    """Normalization shared by the label checker and the scorer; see docs/eval-plan.md."""
    text = unicodedata.normalize("NFKC", text).casefold().translate(_VARIANTS).translate(_MARKUP)
    return "".join(text.split())


@dataclass
class GroupRanks:
    full: int | None  # first rank holding a whole quote of the group
    split: int | None  # first rank holding at least half of a quote contiguously
    doc: int | None  # first rank from any document of the group


def is_split_hit(quote: str, text: str) -> bool:
    match = SequenceMatcher(None, quote, text, autojunk=False).find_longest_match(0, len(quote), 0, len(text))
    return match.size * 2 >= len(quote)


def group_ranks(group: dict, passages: list[tuple[set[str], str]]) -> GroupRanks:
    """`passages`: each with the documents it stands for (its own, and those
    with the same text) and its normalized text."""
    items = [(i["doc"], normalize(i["quote"])) for i in group["any_of"]]
    docs = {d for d, _ in items}
    full = split = doc = None
    for rank, (p_docs, p_text) in enumerate(passages, start=1):
        if not p_docs & docs:
            continue
        doc = doc or rank
        quotes = [q for d, q in items if d in p_docs]
        if full is None and any(q in p_text for q in quotes):
            full = rank
        if split is None and any(is_split_hit(q, p_text) for q in quotes):
            split = rank
        if full is not None:
            break
    return GroupRanks(full, split, doc)


def within(rank: int | None, k: int) -> bool:
    return rank is not None and rank <= k


def score_question(q: dict, passages: list[tuple[str, str]], ks: list[int]) -> dict:
    groups = [group_ranks(g, passages) for g in q["evidence"]]
    n = len(groups)
    out: dict[str, float] = {}
    for k in ks:
        out[f"R@{k}"] = sum(within(g.full, k) for g in groups) / n
        out[f"Full@{k}"] = float(all(within(g.full, k) for g in groups))
        out[f"Doc@{k}"] = sum(within(g.doc, k) for g in groups) / n
        out[f"Split@{k}"] = sum(within(g.split, k) and not within(g.full, k) for g in groups) / n
    firsts = [g.full for g in groups if g.full is not None]
    out["MRR"] = 1 / min(firsts) if firsts else 0.0
    dcg = sum(1 / math.log2(g.full + 1) for g in groups if within(g.full, 10))
    idcg = sum(1 / math.log2(i + 2) for i in range(min(n, 10)))
    # The ideal assumes one group per passage; a passage satisfying several groups
    # (a register row listing three complaints) can exceed it, so cap at 1.
    out["nDCG@10"] = min(1.0, dcg / idcg)
    return out


def mean_rows(rows: list[dict]) -> dict:
    return {key: sum(r[key] for r in rows) / len(rows) for key in rows[0]}


def print_table(title: str, columns: list[str], rows: list[tuple[str, int, dict]]) -> None:
    print(f"\n### {title}\n")
    print("| | n | " + " | ".join(columns) + " |")
    print("|---|---|" + "---|" * len(columns))
    for label, n, metrics in rows:
        print(f"| {label} | {n} | " + " | ".join(f"{metrics[c]:.2f}" for c in columns) + " |")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("golden")
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--k", default="5,10,20")
    args = ap.parse_args()
    ks = [int(k) for k in args.k.split(",")]

    golden = yaml.safe_load(Path(args.golden).read_text())
    scored_qs = [q for q in golden["questions"] if q.get("evidence")]
    skipped = len(golden["questions"]) - len(scored_qs)
    print(f"Golden set {args.golden}: {len(scored_qs)} scored questions, {skipped} without evidence skipped.")

    columns = [f"R@{k}" for k in ks] + [f"Full@{ks[-1]}", f"Doc@{ks[-1]}", f"Split@{ks[-1]}", "MRR", "nDCG@10"]
    overall = []
    for run_path in args.runs:
        run = json.loads(Path(run_path).read_text())
        per_q = {}
        for q in scored_qs:
            passages = [({p["doc"], *p.get("also_in", [])}, normalize(p["text"]))
                        for p in run["results"].get(q["id"], [])]
            per_q[q["id"]] = score_question(q, passages, ks)

        by: dict[str, dict[str, list]] = {"type": defaultdict(list), "lang": defaultdict(list)}
        for q in scored_qs:
            by["type"][q["type"]].append(per_q[q["id"]])
            by["lang"][q["lang"]].append(per_q[q["id"]])

        name = run["system"]
        overall.append((name, len(scored_qs), mean_rows(list(per_q.values()))))
        print_table(f"{name}: by type", columns, [(t, len(r), mean_rows(r)) for t, r in sorted(by["type"].items())])
        print_table(f"{name}: by language", columns, [(l, len(r), mean_rows(r)) for l, r in sorted(by["lang"].items())])
        misses = [qid for qid, m in per_q.items() if m[f"R@{ks[-1]}"] < 1]
        print(f"\nIncomplete at k={ks[-1]}: {', '.join(misses) or 'none'}")

    print_table("Overall", columns, overall)
    return 0


if __name__ == "__main__":
    sys.exit(main())
