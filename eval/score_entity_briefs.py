"""Score overnight entity context briefs & extracted timeline events (Layer 3).

    LANCY_TOKEN=... python eval/score_entity_briefs.py --kb entities-dev
    LANCY_TOKEN=... python eval/score_entity_briefs.py --kb entities-dev --out eval/runs/entity-briefs.json

Deterministic checks per entity in `eval/golden/entity_briefs.yaml`:
- Has brief: whether `entity_brief` exists for `(kb, entity)`
- Facts: share of golden milestone `key_facts` present in `brief.summary`
- Markdown: structured Markdown (bullet list + bold highlights + multi-block)
- Clean: no leaked raw chunk handles (`[C1]`) and, if German, no `ß`
- Lang: detected language of `brief.summary` (and whether it matches `brief_language` when pinned)
- Cites: count of chunk citations stored on `entity_brief`
- Doc events: count of extracted `origin='document'` events vs `min_doc_events`
- ISO dates: share of extracted document events with valid `YYYY-MM-DD` dates
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import quote

import httpx
import yaml

from score_answers import facts_found, text_lang

BASE = os.environ.get("LANCY_NEXT_URL", "http://localhost:8090").rstrip("/") + "/api/v1"
HEADERS = {"Authorization": f"Bearer {os.environ['LANCY_TOKEN']}"} if "LANCY_TOKEN" in os.environ else {}
DEFAULT_GOLDEN = Path(__file__).parent / "golden" / "entity_briefs.yaml"

_CHUNK_HANDLE_RE = re.compile(r"\[C\d+(?:\s*,\s*C?\d+)*\]")
_BULLET_RE = re.compile(r"(?m)^\s*[-*]\s+")
_BOLD_RE = re.compile(r"\*\*[^*\n]+\*\*")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kb", required=True)
    ap.add_argument("--golden", default=str(DEFAULT_GOLDEN))
    ap.add_argument("--out", help="optional path to write detailed JSON report")
    args = ap.parse_args()

    golden = yaml.safe_load(Path(args.golden).read_text())
    rows: list[dict] = []

    with httpx.Client(base_url=BASE, headers=HEADERS, timeout=60) as client:
        brief_lang_setting = "auto"
        r_nw = client.get("/admin/night-window")
        if r_nw.status_code == 200:
            brief_lang_setting = r_nw.json().get("brief_language", "auto")

        for item in golden["entities"]:
            etype, ekey = item["type"], item["key"]
            r = client.get(
                f"/kbs/{quote(args.kb, safe='')}/entities/{quote(etype, safe='')}/{quote(ekey, safe='')}/timeline",
                params={"include_mentions": "true", "limit": 200},
            )
            r.raise_for_status()
            tl = r.json()
            brief = tl.get("brief")
            doc_events = [e for e in tl.get("events", []) if e.get("origin") == "document"]
            valid_dates = sum(1 for e in doc_events if _ISO_DATE_RE.fullmatch(e.get("event_date") or ""))
            date_rate = valid_dates / len(doc_events) if doc_events else 1.0

            if brief and brief.get("summary"):
                text = brief["summary"]
                found = facts_found(item, text)
                facts_rate = sum(found) / len(found) if found else 1.0
                missed = [f for f, ok in zip(item.get("key_facts", []), found) if not ok]
                has_bullets = bool(_BULLET_RE.search(text))
                has_bold = bool(_BOLD_RE.search(text))
                blocks = [b for b in re.split(r"\n\s*\n", text.strip()) if b.strip()]
                is_markdown = has_bullets and has_bold and len(blocks) >= 2
                detected_lang = text_lang(text) or "?"
                has_leaked_handle = bool(_CHUNK_HANDLE_RE.search(text))
                has_eszett = detected_lang == "de" and "ß" in text
                clean = not has_leaked_handle and not has_eszett
                lang_ok = True if brief_lang_setting == "auto" else (detected_lang == brief_lang_setting)
                cites = len(brief.get("citations") or [])
                chars = len(text)
            else:
                facts_rate = 0.0
                missed = list(item.get("key_facts", []))
                is_markdown = False
                detected_lang = "—"
                has_leaked_handle = False
                has_eszett = False
                clean = False
                lang_ok = False
                cites = 0
                chars = 0

            rows.append({
                "entity": f"{etype}:{ekey}",
                "has_brief": bool(brief and brief.get("summary")),
                "facts": facts_rate,
                "missed_facts": missed,
                "markdown": is_markdown,
                "clean": clean,
                "leaked_handle": has_leaked_handle,
                "eszett": has_eszett,
                "lang": detected_lang,
                "lang_ok": lang_ok,
                "cites": cites,
                "chars": chars,
                "doc_events": len(doc_events),
                "min_doc_events": item.get("min_doc_events", 0),
                "iso_date_rate": date_rate,
            })

    print(f"\n### Layer 3: Overnight Brief & Event Quality ({args.kb}, brief_language={brief_lang_setting})\n")
    print("| Entity | Brief | Facts | Markdown | Clean | Lang | Cites | Chars | Doc ev. | ISO dates |")
    print("|---|---:|---:|---:|---:|---|---:|---:|---:|---:|")
    for row in rows:
        ev_str = f"{row['doc_events']}/{row['min_doc_events']}"
        print(
            f"| {row['entity']} | {'yes' if row['has_brief'] else 'no'} | {row['facts']:.2f} | "
            f"{'yes' if row['markdown'] else 'no'} | {'yes' if row['clean'] else 'no'} | "
            f"{row['lang']} | {row['cites']} | {row['chars']} | {ev_str} | {row['iso_date_rate']:.2f} |"
        )

    n = len(rows)
    avg_facts = sum(r["facts"] for r in rows) / n
    md_rate = sum(r["markdown"] for r in rows) / n
    clean_rate = sum(r["clean"] for r in rows) / n
    lang_rate = sum(r["lang_ok"] for r in rows) / n
    brief_rate = sum(r["has_brief"] for r in rows) / n
    ev_ok = sum(r["doc_events"] >= r["min_doc_events"] for r in rows)
    print(
        f"\n**Summary ({n} entities):** briefs {brief_rate:.2f} · key facts {avg_facts:.2f} · "
        f"Markdown {md_rate:.2f} · clean {clean_rate:.2f} · lang ok {lang_rate:.2f} · "
        f"doc events >= min {ev_ok}/{n}"
    )

    for row in rows:
        notes = []
        if row["missed_facts"]:
            notes.append(f"missed facts={row['missed_facts']}")
        if row["leaked_handle"]:
            notes.append("leaked [Cn] handle")
        if row["eszett"]:
            notes.append("contains ß")
        if not row["markdown"] and row["has_brief"]:
            notes.append("not structured Markdown")
        if notes:
            print(f"  - {row['entity']}: {'; '.join(notes)}")

    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps({"kb": args.kb, "brief_language": brief_lang_setting, "entities": rows},
                                             ensure_ascii=False, indent=2))
        print(f"\nWrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
