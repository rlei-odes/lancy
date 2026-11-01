"""Check that every evidence quote in a golden set occurs in its document.

Usage: python check_labels.py <golden.yaml> <corpus_root>

Uses the scorer's normalization, so text-layer artefacts ("V erwendungen") and
parser markup do not cause misses. Supported formats: see doctext.py.
"""

import sys
from pathlib import Path

import yaml

from doctext import document_pages
from score import normalize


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
    print(f"{checked} quotes checked, {failures} missing")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
