"""Check that every evidence quote in a golden set occurs in its document.

Usage: python check_labels.py <golden.yaml> <corpus_root>

Uses the scorer's normalization, so text-layer artefacts ("V erwendungen") and
parser markup do not cause misses. Supported formats: see doctext.py. Also
checks that each golden answer contains its own `key_facts`.
"""

import json
import sys
from functools import cache
from pathlib import Path

import yaml

from doctext import document_pages
from score import normalize
from score_answers import facts_found


@cache
def _entity_texts(root: Path) -> dict[str, str]:
    """Searchable master-data + ERP-event text per `entity:<type>:<key>`."""
    out: dict[str, list[str]] = {}
    master_path = root / "master_data.json"
    if master_path.exists():
        for e in json.loads(master_path.read_text()).get("entities", []):
            key = f"entity:{e['type']}:{e['key']}"
            parts = [e["key"], e.get("label") or "", e.get("status") or ""]
            parts += [a["alias"] for a in e.get("aliases", [])]
            parts += [f"{k}: {v}" for k, v in (e.get("attributes") or {}).items()]
            out.setdefault(key, []).extend(parts)
    events_path = root / "erp_events.json"
    if events_path.exists():
        for ev in json.loads(events_path.read_text()).get("events", []):
            refs = ", ".join(r["ref"] for r in ev.get("references", []))
            line = f"{ev.get('event_date', '')} [{ev.get('category', '')}]: {ev.get('summary', '')} (Ref: {refs})"
            for ref in ev.get("entities", []):
                out.setdefault(f"entity:{ref['type']}:{ref['key']}", []).append(line)
    return {k: "\n".join(v) for k, v in out.items()}


def main(golden_path: str, corpus_root: str) -> int:
    root = Path(corpus_root)
    golden = yaml.safe_load(Path(golden_path).read_text())
    failures = checked = 0
    for q in golden["questions"]:
        for group in q.get("evidence", []):
            for item in group["any_of"]:
                if item["doc"].startswith("entity:"):
                    haystack = normalize(_entity_texts(root).get(item["doc"], ""))
                    page = None
                else:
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
