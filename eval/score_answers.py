"""Score answer runs against a golden set, without a judge.

Usage: python score_answers.py <golden.yaml> <answers.json> [...] [--review review.md]

Deterministic metrics (docs/eval-plan.md, "Generation"), per question type:

- Abstain: `must_abstain` questions answered with status insufficient_evidence.
- Answered / Complete: other questions with a status other than
  insufficient_evidence / with status answered.
- Shown R: evidence groups satisfied by the passages the model was shown (the
  retrieval ceiling of the answer), matched as in score.py.
- Cited R: evidence groups satisfied by the passages the answer cites.
- Quote: citations whose quote occurs in the cited passage.
- Cit. doc: citations to a document of the question's evidence. Other
  documents can support a claim too, so this is a lower bound of precision.

Answer correctness needs a judge calibrated against human labels; `--review`
writes the answers next to the golden answers for reading.
"""

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median

import yaml

from score import group_ranks, normalize

COLUMNS = ["Abstain", "Answered", "Complete", "Shown R", "Cited R", "Quote", "Cit. doc"]


def mean(values: list) -> float | None:
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def score_question(q: dict, r: dict) -> dict:
    sources = {s["handle"]: s for s in r["sources"]}
    cited = list(dict.fromkeys(x["source"] for c in r["claims"] for x in c["citations"]))
    citations = [x for c in r["claims"] for x in c["citations"]]
    abstained = r["status"] == "insufficient_evidence"
    out: dict = {k: None for k in COLUMNS}
    if q.get("must_abstain"):
        out["Abstain"] = float(abstained)
    else:
        out["Answered"] = float(not abstained)
        out["Complete"] = float(r["status"] == "answered")
    if q.get("evidence"):
        shown = [(s["doc"], normalize(s["text"])) for s in r["sources"]]
        used = [(sources[h]["doc"], normalize(sources[h]["text"])) for h in cited]
        out["Shown R"] = mean([float(group_ranks(g, shown).full is not None) for g in q["evidence"]])
        out["Cited R"] = mean([float(group_ranks(g, used).full is not None) for g in q["evidence"]])
        docs = {i["doc"] for g in q["evidence"] for i in g["any_of"]}
        out["Cit. doc"] = mean([float(sources[x["source"]]["doc"] in docs) for x in citations])
    out["Quote"] = mean([float(x["quote_found"]) for x in citations])
    return out


def table_rows(groups: dict[str, list[dict]]) -> list[tuple[str, int, dict]]:
    rows = []
    for label, items in sorted(groups.items()):
        rows.append((label, len(items), {c: mean([i[c] for i in items]) for c in COLUMNS}))
    return rows


def print_rows(title: str, rows: list[tuple[str, int, dict]]) -> None:
    """As score.print_table; a column without values for a group shows "—"."""
    print(f"\n### {title}\n")
    print("| | n | " + " | ".join(COLUMNS) + " |")
    print("|---|---|" + "---|" * len(COLUMNS))
    for label, n, m in rows:
        print(f"| {label} | {n} | " + " | ".join("—" if m[c] is None else f"{m[c]:.2f}" for c in COLUMNS) + " |")


def review(golden: dict, run: dict) -> str:
    lines = [f"# Answers: {run['system']}", "", f"Model {run['config']['model']}, "
             f"prompt {run['config']['prompt_version']}, KB {run['config']['kb']}.", ""]
    for q in golden["questions"]:
        r = run["results"].get(q["id"])
        if r is None:
            continue
        docs = {s["handle"]: s["doc"].rsplit("/", 1)[-1] for s in r["sources"]}
        lines += [f"## {q['id']} ({q['type']}, {q['lang']}{', must abstain' if q.get('must_abstain') else ''})", "",
                  f"**Question:** {q['question']}", "", f"**Golden:** {q['answer']}", "",
                  f"**Status:** {r['status']}" + (f"; missing: {r['missing']}" if r["missing"] else ""), ""]
        for c in r["claims"]:
            refs = ", ".join(f"{x['source']} {docs[x['source']]}{'' if x['quote_found'] else ' (quote not found)'}"
                             for x in c["citations"])
            lines.append(f"- {c['text']} [{refs}]")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("golden")
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--review", help="write the answers of the last run next to the golden answers")
    args = ap.parse_args()

    golden = yaml.safe_load(Path(args.golden).read_text())
    overall = []
    for run_path in args.runs:
        run = json.loads(Path(run_path).read_text())
        qs = [q for q in golden["questions"] if q["id"] in run["results"]]
        per_q = {q["id"]: score_question(q, run["results"][q["id"]]) for q in qs}
        by_type: dict[str, list[dict]] = defaultdict(list)
        for q in qs:
            by_type[q["type"]].append(per_q[q["id"]])
        name = run["system"]
        print_rows(f"{name}: by type", table_rows(by_type))
        overall += table_rows({name: list(per_q.values())})

        results = [run["results"][q["id"]] for q in qs]
        gen = [r["timings_ms"]["generate"] for r in results]
        claims = [len(r["claims"]) for r in results]
        cites = [len(c["citations"]) for r in results for c in r["claims"]]
        print(f"\nGenerate: median {median(gen) / 1000:.1f}s, max {max(gen) / 1000:.1f}s; "
              f"claims per answer median {median(claims)}, citations per claim median {median(cites) if cites else 0}")
        wrong = [q["id"] for q in qs if per_q[q["id"]]["Abstain"] == 0 or per_q[q["id"]]["Answered"] == 0]
        print(f"Abstention wrong (answered a must-abstain, or abstained on an answerable): {', '.join(wrong) or 'none'}")
        uncited = [q["id"] for q in qs if (per_q[q["id"]]["Cited R"] or 0) < (per_q[q["id"]]["Shown R"] or 0)]
        print(f"Shown evidence not cited: {', '.join(uncited) or 'none'}")
        if args.review:
            Path(args.review).write_text(review(golden, run))

    print_rows("Overall", overall)
    return 0


if __name__ == "__main__":
    sys.exit(main())
