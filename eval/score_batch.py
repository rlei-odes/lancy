"""Score batch analysis runs against the batch golden set, or check its labels.

    python score_batch.py golden/batch.yaml runs/batch-base-r1.json [...]
    python score_batch.py golden/batch.yaml --check corpus

Per question type and set:
- Correct: answers that match `expect` (a boolean or choice exactly, a number
  within 0.5 % , a text containing every key fact; null where the document
  does not state it).
- Null right: of the questions whose answer is null, those answered null.
- Missed: of the questions with an answer, those answered null.
- Quote: of the answers given, those whose quote the server found in the
  document (`quote_found`).
`--check` verifies that every evidence quote occurs in its document.
"""

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

import yaml

from doctext import document_pages
from score import normalize
from score_answers import facts_found

COLUMNS = ["Correct", "Null right", "Missed", "Quote"]


def right(q: dict, e: dict, a: dict) -> bool:
    got = a.get("answer")
    if "facts" in e:
        return got is not None and all(facts_found({"key_facts": e["facts"]}, str(got)))
    accepted = [e["answer"], *e.get("accept", [])]
    match q["type"]:
        case "number":
            return any(g is None and got is None or g is not None and isinstance(got, (int, float))
                       and abs(got - g) <= abs(g) * 0.005 for g in accepted)
        case "choice" | "text":
            return any((g is None and got is None) or (g is not None and isinstance(got, str)
                       and normalize(got) == normalize(str(g))) for g in accepted)
        case _:
            return got in accepted


def check(golden: dict, corpus: Path) -> int:
    bad = 0
    for s in golden["sets"]:
        ids = {q["id"] for q in s["questions"]}
        for d in s["documents"]:
            text = normalize(" ".join(document_pages(corpus, d["doc"])))
            for qid, e in d["expect"].items():
                if qid not in ids:
                    print(f"{d['doc']}: unknown question {qid}")
                    bad += 1
                elif "quote" in e and normalize(e["quote"]) not in text:
                    print(f"{d['doc']} {qid}: quote not found: {e['quote']}")
                    bad += 1
                elif "quote" not in e and not (e.get("answer", "") is None):
                    print(f"{d['doc']} {qid}: an answer without a quote")
                    bad += 1
    n = sum(len(d["expect"]) for s in golden["sets"] for d in s["documents"])
    print(f"{n} labels, {bad} problems")
    return 1 if bad else 0


def score(golden: dict, run: dict) -> dict[tuple[str, str], dict[str, list[float]]]:
    out: dict[tuple[str, str], dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for s in golden["sets"]:
        types = {q["id"]: q for q in s["questions"]}
        for d in s["documents"]:
            r = run["results"][s["name"]][d["doc"]]
            for qid, e in d["expect"].items():
                q, a = types[qid], r["answers"][qid]
                cell = out[(s["name"], q["type"])]
                cell["Correct"].append(float(right(q, e, a)))
                if "facts" not in e and e["answer"] is None:
                    cell["Null right"].append(float(a.get("answer") is None))
                else:
                    cell["Missed"].append(float(a.get("answer") is None))
                if a.get("answer") is not None:
                    cell["Quote"].append(float(bool(a.get("quote_found"))))
    return out


def fmt(values: list[float]) -> str:
    return f"{sum(values) / len(values):.2f}" if values else "–"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("golden")
    ap.add_argument("runs", nargs="*")
    ap.add_argument("--check", type=Path, metavar="CORPUS", help="verify the evidence quotes instead")
    args = ap.parse_args()
    golden = yaml.safe_load(Path(args.golden).read_text())
    if args.check:
        return check(golden, args.check)

    for path in args.runs:
        run = json.loads(Path(path).read_text())
        cells = score(golden, run)
        print(f"### {path}\n\n| Set | Type | n | {' | '.join(COLUMNS)} |\n|---|---|---|{'---|' * len(COLUMNS)}")
        total: dict[str, list[float]] = defaultdict(list)
        for (name, qtype), cell in sorted(cells.items()):
            print(f"| {name} | {qtype} | {len(cell['Correct'])} | {' | '.join(fmt(cell[c]) for c in COLUMNS)} |")
            for c in COLUMNS:
                total[c] += cell[c]
        print(f"| **all** | | {len(total['Correct'])} | {' | '.join(fmt(total[c]) for c in COLUMNS)} |")
        ms = sorted(r["ms"] for docs in run["results"].values() for r in docs.values())
        print(f"\nPer document: median {ms[len(ms) // 2] / 1000:.1f}s, max {ms[-1] / 1000:.1f}s\n")
        wrong = [f"{name}/{Path(doc).stem}/{qid}: {r['answers'][qid].get('answer')!r}"
                 for s in golden["sets"] for name in [s["name"]] for d in s["documents"] for doc in [d["doc"]]
                 for r in [run["results"][name][doc]] for qid, e in d["expect"].items()
                 if not right(next(q for q in s["questions"] if q["id"] == qid), e, r["answers"][qid])]
        if wrong:
            print("Wrong: " + "; ".join(wrong) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
