"""Score entity linking and ERP event mapping accuracy against a dataset manifest.

    LANCY_TOKEN=... python eval/score_entity_links.py --kb entities-dev
    LANCY_TOKEN=... python eval/score_entity_links.py --kb entities-dev --out eval/runs/entity-links.json

Layer 1 of the ADR 0005 entity-graph eval: deterministic, zero LLM cost.
Compares live timelines in `kb` against `expected_links` in
`synthetic_entities_dataset/manifest.json` and `erp_events.json`.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import quote

import httpx

BASE = os.environ.get("LANCY_NEXT_URL", "http://localhost:8090").rstrip("/") + "/api/v1"
HEADERS = {"Authorization": f"Bearer {os.environ['LANCY_TOKEN']}"} if "LANCY_TOKEN" in os.environ else {}
DEFAULT_DATASET = Path(__file__).parent.parent / "synthetic_entities_dataset"

# Docs whose project link depends on ERP references (no canonical key or alias in text).
ERP_BRIDGE_DOCS = {"8D-2025-031", "CMP-2025-044", "8D-2025-046"}
# Docs whose project link depends on an alias (customer part no. or context-guarded short ID).
ALIAS_ONLY_DOCS = {"MAIL-2025-0408", "MAIL-2025-0311", "REK-2025-012", "VN-2025-058", "PB-2025-061"}


def _prf(tp: int, fp: int, fn: int) -> dict[str, float]:
    p = tp / (tp + fp) if (tp + fp) else 1.0
    r = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = 2 * p * r / (p + r) if (p + r) else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "precision": p, "recall": r, "f1": f1}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kb", required=True)
    ap.add_argument("--dataset", default=str(DEFAULT_DATASET))
    ap.add_argument("--out", help="optional path to write detailed JSON report")
    args = ap.parse_args()

    ds = Path(args.dataset)
    master = json.loads((ds / "master_data.json").read_text())
    manifest = json.loads((ds / "manifest.json").read_text())
    erp_events = json.loads((ds / "erp_events.json").read_text())["events"]

    expected: dict[tuple[str, str, str, str], str] = {}
    trap_docs: set[tuple[str, str]] = set()
    for d in manifest["documents"]:
        dk = (d["doc_id"], d["revision"])
        if not d["expected_links"]:
            trap_docs.add(dk)
        for lk in d["expected_links"]:
            expected[(d["doc_id"], d["revision"], lk["type"], lk["key"])] = lk["role"]

    found: dict[tuple[str, str, str, str], tuple[str, str]] = {}
    erp_diffs: list[str] = []
    source_counts: Counter[str] = Counter()

    with httpx.Client(base_url=BASE, headers=HEADERS, timeout=60) as client:
        for e in master["entities"]:
            etype, ekey = e["type"], e["key"]
            r = client.get(
                f"/kbs/{quote(args.kb, safe='')}/entities/{quote(etype, safe='')}/{quote(ekey, safe='')}/timeline",
                params={"include_mentions": "true", "limit": 200},
            )
            r.raise_for_status()
            tl = r.json()
            for d in tl["documents"]:
                k = (d["doc_id"], d["revision"], etype, ekey)
                found[k] = (d["role"], d["source"])
                source_counts[d["source"]] += 1
            want_erp = sum(1 for ev in erp_events if {"type": etype, "key": ekey} in ev["entities"])
            got_erp = tl["counts"]["erp_events"]
            if got_erp != want_erp:
                erp_diffs.append(f"{etype}:{ekey}: got {got_erp} ERP events, expected {want_erp}")

    exp_keys = set(expected)
    got_keys = set(found)
    overall = _prf(len(exp_keys & got_keys), len(got_keys - exp_keys), len(exp_keys - got_keys))

    by_role: dict[str, dict[str, float]] = {}
    for role in ("subject", "mention"):
        ek = {k for k, v in expected.items() if v == role}
        gk = {k for k, (v, _) in found.items() if v == role}
        by_role[role] = _prf(len(ek & gk), len(gk - ek), len(ek - gk))

    shared = exp_keys & got_keys
    role_exact = sum(1 for k in shared if expected[k] == found[k][0])
    role_acc = role_exact / len(shared) if shared else 1.0

    trap_fps = [k for k in got_keys if (k[0], k[1]) in trap_docs]
    trap_docs_hit = len({(k[0], k[1]) for k in trap_fps})

    bridge_exp = {k for k in exp_keys if k[0] in ERP_BRIDGE_DOCS and k[2] == "project"}
    bridge_hit = bridge_exp & got_keys
    alias_exp = {k for k in exp_keys if k[0] in ALIAS_ONLY_DOCS and k[2] == "project"}
    alias_hit = alias_exp & got_keys

    misses = sorted(exp_keys - got_keys)
    extras = sorted(got_keys - exp_keys)
    role_mismatches = sorted(
        (k, expected[k], found[k][0], found[k][1]) for k in shared if expected[k] != found[k][0]
    )

    print(f"\n### Layer 1: Entity Linking Accuracy ({args.kb})\n")
    print("| Slice | TP | FP | FN | Precision | Recall | F1 |")
    print("|---|---:|---:|---:|---:|---:|---:|")
    for label, m in [("Overall (any role)", overall), ("Subject", by_role["subject"]), ("Mention", by_role["mention"])]:
        print(
            f"| {label} | {m['tp']} | {m['fp']} | {m['fn']} | "
            f"{m['precision']:.2f} | {m['recall']:.2f} | {m['f1']:.2f} |"
        )

    print(f"\n- **Role accuracy (on matched pairs):** {role_exact}/{len(shared)} ({role_acc:.2f})")
    print(f"- **Trap false positives:** {len(trap_fps)} links across {trap_docs_hit}/{len(trap_docs)} trap docs")
    print(f"- **ERP-bridge project recall:** {len(bridge_hit)}/{len(bridge_exp)} ({len(bridge_hit) / max(1, len(bridge_exp)):.2f})")
    print(f"- **Alias-only project recall:** {len(alias_hit)}/{len(alias_exp)} ({len(alias_hit) / max(1, len(alias_exp)):.2f})")
    print(f"- **ERP event count parity:** {len(master['entities']) - len(erp_diffs)}/{len(master['entities'])} entities exact")
    print(f"- **Link sources:** {', '.join(f'{k}={v}' for k, v in sorted(source_counts.items()))}")

    if misses:
        print("\nMissed links:")
        for k in misses:
            print(f"  - {k[0]} rev {k[1]} -> {k[2]}:{k[3]} (expected {expected[k]})")
    if extras:
        print("\nFalse-positive links:")
        for k in extras:
            print(f"  - {k[0]} rev {k[1]} -> {k[2]}:{k[3]} (got {found[k][0]} via {found[k][1]})")
    if role_mismatches:
        print("\nRole mismatches:")
        for k, want, got, src in role_mismatches:
            print(f"  - {k[0]} rev {k[1]} -> {k[2]}:{k[3]}: got {got} ({src}), expected {want}")
    if erp_diffs:
        print("\nERP event count mismatches:")
        for d in erp_diffs:
            print(f"  - {d}")

    report = {
        "kb": args.kb,
        "overall": overall,
        "by_role": by_role,
        "role_accuracy": role_acc,
        "trap_false_positives": len(trap_fps),
        "trap_docs_total": len(trap_docs),
        "erp_bridge_recall": len(bridge_hit) / max(1, len(bridge_exp)),
        "alias_only_recall": len(alias_hit) / max(1, len(alias_exp)),
        "erp_event_mismatches": erp_diffs,
        "link_sources": dict(source_counts),
        "misses": [list(k) for k in misses],
        "extras": [list(k) for k in extras],
        "role_mismatches": [[list(k), want, got, src] for k, want, got, src in role_mismatches],
    }
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2))
        print(f"\nWrote {args.out}")
    return 0 if not (misses or extras or role_mismatches or erp_diffs) else 1


if __name__ == "__main__":
    sys.exit(main())
