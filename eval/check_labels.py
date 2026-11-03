"""Check that every evidence quote in a golden set occurs in its document.

Usage: python check_labels.py <golden.yaml> <corpus_root>

Uses the scorer's normalization, so text-layer artefacts ("V erwendungen") and
parser markup do not cause misses. Supported formats: see doctext.py. Also
checks that each golden answer contains its own `key_facts`.
"""

import sys
from pathlib import Path

import yaml

from doctext import document_pages
from score import normalize
from score_answers import facts_found


def main(golden_path: str, corpus_root: str) -> int:
    root = Path(corpus_root)
    golden = yaml.safe_load(Path(golden_path).read_text())
    failures = checked = 0
    for q in golden["questions"]:
        for group in q.get("evidence", []):
            for item in group["any_of"]:
                pages = [normalize(p) for p in document_pages(root, item["doc"])]
                page = item.get("page")
                haystack = pages[page - 1] if page else "".join(pages)
                checked += 1
                if normalize(item["quote"]) not in haystack:
                    failures += 1
                    where = f"page {page}" if page else "any page"
                    print(f"MISS {q['id']}: {item['doc']} ({where}): {item['quote']!r}")
    facts = fact_failures = 0
    for q in golden["questions"]:
        for fact, ok in zip(q.get("key_facts", []), facts_found(q, q["answer"])):
            facts += 1
            if not ok:
                fact_failures += 1
                print(f"FACT {q['id']}: {fact!r} not in the golden answer")
    print(f"{checked} quotes checked, {failures} missing; {facts} key facts checked, {fact_failures} not in the answer")
    return 1 if failures or fact_failures else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
