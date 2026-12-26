"""Score answer runs against a golden set, without a judge.

Usage: python score_answers.py <golden.yaml> <answers.json> [...] [--review review.md]

Deterministic metrics (docs/eval-plan.md, "Generation"), per question type:

- Abstain: `must_abstain` questions answered with status insufficient_evidence.
- Answered / Complete: other questions with a status other than
  insufficient_evidence / with status answered.
- Facts / Correct: share of the question's `key_facts` found in the text of the
  answer's claims / questions with all of them found. Claims that cite only
  superseded or invalid document versions do not count. Matched like quotes, with
  a comma between two digits read as a decimal point.
- Lang: answers with claims written in the question's language (`lang`),
  told by the function words of the four golden-set languages.
- Shown R: evidence groups satisfied by the passages the model was shown (the
  retrieval ceiling of the answer), matched as in score.py.
- Cited R: evidence groups satisfied by the passages the answer cites.
- Quote: citations whose quote occurs in the cited passage.
- Cit. doc: citations to a document of the question's evidence. Other
  documents can support a claim too, so this is a lower bound of precision.

Key facts are a lower bound of correctness: they check what a correct answer
must state, not what else it claims. `--review` writes the answers next to the
golden answers for reading.
"""

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median

import yaml

from score import group_ranks, normalize

COLUMNS = ["Abstain", "Answered", "Complete", "Facts", "Correct", "Lang", "Shown R", "Cited R", "Quote", "Cit. doc"]
ENTITY_COLUMNS = ["Scope leak", "Entity cite"]
DECIMAL_COMMA = re.compile(r"(?<=\d),(?=\d)")
# Function words per language of the golden sets: enough to tell which of the
# four an answer is written in.
STOPWORDS = {
    "de": set("der die das und ist nicht mit für von wird werden ein eine im auf zu des den dem bei nach wurde sind oder auch".split()),
    "en": set("the and is not with for of are was be to in on by a an this that at were has or".split()),
    "fr": set("le la les et est pas avec pour des une un du dans sur par au aux ce qui sont été ou".split()),
    "it": set("il lo gli e è non con per di del della dei un una nel sul da che sono stato o".split()),
}
WORD = re.compile(r"[^\W\d_]+")


def text_lang(text: str) -> str | None:
    """The golden-set language whose function words occur most in `text`."""
    words = [w.casefold() for w in WORD.findall(text)]
    counts = {lang: sum(w in stop for w in words) for lang, stop in STOPWORDS.items()}
    best = max(counts, key=counts.get)
    return best if counts[best] else None


def mean(values: list) -> float | None:
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def fact_text(text: str) -> str:
    """Normalization for key facts: as for quotes, with "4,5" read as "4.5"."""
    return DECIMAL_COMMA.sub(".", normalize(text))


def facts_found(q: dict, text: str) -> list[bool]:
    """Per key fact: does the text contain it, or one of its alternatives."""
    haystack = fact_text(text)
    return [any(fact_text(alt) in haystack for alt in (f if isinstance(f, list) else [f])) for f in q.get("key_facts", [])]


def _entity_doc_map(manifest_path: str) -> dict[tuple[str, str, str], set[str]]:
    """Map (entity_type, entity_key, role) -> set of corpus-relative doc paths."""
    raw = json.loads(Path(manifest_path).read_text())
    mapping: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for d in raw["documents"]:
        rel = d.get("doc") or d["file"]
        for lk in d.get("expected_links", []):
            mapping[(lk["type"], lk["key"], lk["role"])].add(rel)
    return mapping


def score_question(q: dict, r: dict, entity_docs: dict[tuple[str, str, str], set[str]] | None = None) -> dict:
    sources = {s["handle"]: s for s in r["sources"]}
    cited = list(dict.fromkeys(x["source"] for c in r["claims"] for x in c["citations"]))
    citations = [x for c in r["claims"] for x in c["citations"]]
    abstained = r["status"] == "insufficient_evidence"
    out: dict = {k: None for k in COLUMNS + ENTITY_COLUMNS}
    if q.get("must_abstain"):
        out["Abstain"] = float(abstained)
    else:
        out["Answered"] = float(not abstained)
        out["Complete"] = float(r["status"] == "answered")
        # A claim citing only superseded or invalid versions states an earlier
        # value; it cannot supply a key fact of the current one.
        current = [c for c in r["claims"]
                   if any(not (x.get("superseded") or x.get("invalid")) for x in c["citations"])]
        if found := facts_found(q, " ".join(c["text"] for c in current)):
            out["Facts"] = mean([float(f) for f in found])
            out["Correct"] = float(all(found))
    if (lang := text_lang(" ".join(c["text"] for c in r["claims"]))) is not None:
        out["Lang"] = float(lang == q["lang"])
    if q.get("evidence"):
        # A source stands for its own document and those with the same passage (also_in).
        def docs(s: dict) -> set[str]:
            return {s["doc"], *(o["doc"] for o in s.get("also_in") or [])}

        shown = [(docs(s), normalize(s["text"])) for s in r["sources"]]
        used = [(docs(sources[h]), normalize(sources[h]["text"])) for h in cited]
        out["Shown R"] = mean([float(group_ranks(g, shown).full is not None) for g in q["evidence"]])
        out["Cited R"] = mean([float(group_ranks(g, used).full is not None) for g in q["evidence"]])
        ev_docs = {i["doc"] for g in q["evidence"] for i in g["any_of"]}
        out["Cit. doc"] = mean([float(sources[x["source"]]["doc"] in ev_docs) for x in citations])
        if any(d.startswith("entity:") for d in ev_docs):
            out["Entity cite"] = float(
                any(sources[x["source"]]["doc"].startswith("entity:") and x["quote_found"] for x in citations)
            )
    if entity_docs is not None and q.get("entities"):
        allowed: set[str] = set()
        roles = ("subject", "mention") if q.get("include_entity_mentions") else ("subject",)
        for ref in q["entities"]:
            for role in roles:
                allowed |= entity_docs.get((ref["type"], ref["key"], role), set())
        doc_cites = [x for x in citations if not sources[x["source"]]["doc"].startswith("entity:")]
        if doc_cites:
            out["Scope leak"] = mean([float(sources[x["source"]]["doc"] not in allowed) for x in doc_cites])
    out["Quote"] = mean([float(x["quote_found"]) for x in citations])
    return out


def table_rows(groups: dict[str, list[dict]], cols: list[str] = COLUMNS) -> list[tuple[str, int, dict]]:
    rows = []
    for label, items in sorted(groups.items()):
        rows.append((label, len(items), {c: mean([i[c] for i in items]) for c in cols}))
    return rows


def print_rows(title: str, rows: list[tuple[str, int, dict]], cols: list[str] = COLUMNS) -> None:
    """As score.print_table; a column without values for a group shows "—"."""
    print(f"\n### {title}\n")
    print("| | n | " + " | ".join(cols) + " |")
    print("|---|---|" + "---|" * len(cols))
    for label, n, m in rows:
        print(f"| {label} | {n} | " + " | ".join("—" if m[c] is None else f"{m[c]:.2f}" for c in cols) + " |")


def review(golden: dict, run: dict) -> str:
    lines = [f"# Answers: {run['system']}", "", f"Model {run['config']['model']}, "
             f"prompt {run['config']['prompt_version']}, KB {run['config']['kb']}.", ""]
    for q in golden["questions"]:
        r = run["results"].get(q["id"])
        if r is None:
            continue
        docs = {s["handle"]: s["doc"].rsplit("/", 1)[-1] for s in r["sources"]}
        found = facts_found(q, " ".join(c["text"] for c in r["claims"]))
        missed = [f for f, ok in zip(q.get("key_facts", []), found) if not ok]
        lines += [f"## {q['id']} ({q['type']}, {q['lang']}{', must abstain' if q.get('must_abstain') else ''})", "",
                  f"**Question:** {q['question']}", "", f"**Golden:** {q['answer']}", "",
                  f"**Status:** {r['status']}" + (f"; missing: {r['missing']}" if r["missing"] else ""), ""]
        if missed:
            lines += [f"**Key facts not found:** {missed}", ""]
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
    ap.add_argument("--entity-manifest", help="JSON manifest with expected_links to also score Scope leak & Entity cite")
    args = ap.parse_args()

    golden = yaml.safe_load(Path(args.golden).read_text())
    entity_docs = _entity_doc_map(args.entity_manifest) if args.entity_manifest else None
    cols = COLUMNS + ENTITY_COLUMNS if entity_docs is not None else COLUMNS
    overall = []
    for run_path in args.runs:
        run = json.loads(Path(run_path).read_text())
        qs = [q for q in golden["questions"] if q["id"] in run["results"]]
        per_q = {q["id"]: score_question(q, run["results"][q["id"]], entity_docs) for q in qs}
        by_type: dict[str, list[dict]] = defaultdict(list)
        for q in qs:
            by_type[q["type"]].append(per_q[q["id"]])
        name = run["system"]
        print_rows(f"{name}: by type", table_rows(by_type, cols), cols)
        overall += table_rows({name: list(per_q.values())}, cols)

        results = [run["results"][q["id"]] for q in qs]
        gen = [r["timings_ms"]["generate"] for r in results]
        claims = [len(r["claims"]) for r in results]
        cites = [len(c["citations"]) for r in results for c in r["claims"]]
        agent_searches = [sum(1 for st in r["steps"] if st["by"] == "agent") for r in results]
        print(f"\nGenerate: median {median(gen) / 1000:.1f}s, max {max(gen) / 1000:.1f}s; "
              f"claims per answer median {median(claims)}, citations per claim median {median(cites) if cites else 0}; "
              f"agent searches mean {sum(agent_searches) / max(1, len(agent_searches)):.2f} (max {max(agent_searches, default=0)})")
        wrong = [q["id"] for q in qs if per_q[q["id"]]["Abstain"] == 0 or per_q[q["id"]]["Answered"] == 0]
        print(f"Abstention wrong (answered a must-abstain, or abstained on an answerable): {', '.join(wrong) or 'none'}")
        incorrect = [q["id"] for q in qs if per_q[q["id"]]["Correct"] == 0]
        print(f"Key facts missing: {', '.join(incorrect) or 'none'}")
        uncited = [q["id"] for q in qs if (per_q[q["id"]]["Cited R"] or 0) < (per_q[q["id"]]["Shown R"] or 0)]
        print(f"Shown evidence not cited: {', '.join(uncited) or 'none'}")
        if run.get("failed"):
            print(f"Failed on the server, not scored: {', '.join(f'{k} ({v})' for k, v in run['failed'].items())}")
        if args.review:
            Path(args.review).write_text(review(golden, run))

    print_rows("Overall", overall, cols)
    return 0


if __name__ == "__main__":
    sys.exit(main())
