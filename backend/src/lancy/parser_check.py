"""Parser upgrade check: what a Docling (or docling-core) upgrade changes in
the chunks of a fixed sample (also an upgrade of the PDF text library,
pypdfium2 or docling-parse), before it reaches an index.

    python -m lancy.parser_check snapshot <corpus> [--files sample.txt] --out before.json
    (upgrade)
    python -m lancy.parser_check snapshot <corpus> [--files sample.txt] --out after.json
    python -m lancy.parser_check diff before.json after.json

A snapshot parses and chunks each file as the ingest does (through the parse
cache, which is keyed by the Docling and PDF library versions, so the run
after an upgrade parses again) and keeps per document: the chunks' text hashes and token
sizes, the characters, the quality warnings (lancy.quality), or the error.
The diff lists the documents that changed: chunks kept, added and removed,
the token total, warnings that appeared or went away, documents that fail
now or no longer. No document text is kept, only hashes and counts, so a
snapshot of private documents says nothing about their content.
"""

import argparse
import hashlib
import json
import sys
from importlib.metadata import version
from pathlib import Path

from lancy import parsing, quality
from lancy.config import settings


def _files(corpus: Path, listed: Path | None) -> list[Path]:
    """The sample: the files named in `listed` (one path per line, relative to
    the corpus; blank lines and # comments skipped), else every file of a
    format Lancy reads."""
    if listed is None:
        return sorted(p for p in corpus.rglob("*") if p.suffix.lower() in parsing.SUFFIXES)
    lines = [line.strip() for line in listed.read_text().splitlines()]
    return [corpus / line for line in lines if line and not line.startswith("#")]


def document(path: Path, doc: str) -> dict:
    """One document's chunks as hashes and sizes, with its quality warnings.
    Blocking."""
    parsed = parsing.parse(path)
    chars = parsing.clean(parsed)
    chunks = parsing.chunk(parsed, "check", doc)
    checks = quality.check(parsed, chunks, chars, settings().chunk_max_tokens)
    return {
        "chunks": [hashlib.sha256(c.content.encode()).hexdigest()[:16] for c in chunks],
        "tokens": [c.meta["tokens"] for c in chunks],
        "chars": sum(len(c.content) for c in chunks),
        "parts": len(parsed.parts),
        "warnings": checks["warnings"],
    }


def snapshot(corpus: Path, listed: Path | None) -> dict:
    s = settings()
    docs: dict[str, dict] = {}
    files = _files(corpus, listed)
    for n, path in enumerate(files, 1):
        doc = path.relative_to(corpus).as_posix()
        try:
            docs[doc] = document(path, doc)
        except Exception as exc:  # recorded per document: a failure is a finding of the check
            docs[doc] = {"error": f"{type(exc).__name__}: {exc}"}
        print(f"[{n}/{len(files)}] {doc}", file=sys.stderr)
    return {
        "docling": version("docling"),
        "docling_core": version("docling-core"),
        "pdf_library": parsing.pdf_library(),
        "settings": {"pdf_backend": s.pdf_backend, "table_vlm": s.table_vlm, "chunk_max_tokens": s.chunk_max_tokens,
                     "tokenizer": s.tokenizer},
        "documents": docs,
    }


def diff(before: dict, after: dict) -> dict:
    """Per document that differs: what changed. Unchanged documents are only
    counted."""
    changed: dict[str, dict] = {}
    same = 0
    for doc in sorted(before["documents"].keys() | after["documents"].keys()):
        b, a = before["documents"].get(doc), after["documents"].get(doc)
        if b is None or a is None:
            changed[doc] = {"only_in": "before" if a is None else "after"}
            continue
        if "error" in b or "error" in a:
            if b.get("error") != a.get("error"):
                changed[doc] = {"error_before": b.get("error"), "error_after": a.get("error")}
            else:
                same += 1
            continue
        if b["chunks"] == a["chunks"] and b["warnings"] == a["warnings"]:
            same += 1
            continue
        kept = len(set(b["chunks"]) & set(a["chunks"]))
        changed[doc] = {
            "chunks": [len(b["chunks"]), len(a["chunks"])],
            "kept": kept,
            "removed": len(set(b["chunks"]) - set(a["chunks"])),
            "added": len(set(a["chunks"]) - set(b["chunks"])),
            "tokens": [sum(b["tokens"]), sum(a["tokens"])],
            "chars": [b["chars"], a["chars"]],
            "warnings_new": sorted(set(a["warnings"]) - set(b["warnings"])),
            "warnings_gone": sorted(set(b["warnings"]) - set(a["warnings"])),
        }
    return {"versions": {k: [before.get(k), after.get(k)] for k in ("docling", "docling_core", "pdf_library")},
            "settings_differ": before.get("settings") != after.get("settings"),
            "unchanged": same, "changed": changed}


def _summary(d: dict) -> str:
    lines = [f"docling {d['versions']['docling'][0]} → {d['versions']['docling'][1]}, "
             f"docling-core {d['versions']['docling_core'][0]} → {d['versions']['docling_core'][1]}, "
             f"PDF text {d['versions']['pdf_library'][0]} → {d['versions']['pdf_library'][1]}"]
    if d["settings_differ"]:
        lines.append("the snapshots were taken with different parse settings: changes may come from those")
    lines.append(f"{d['unchanged']} documents unchanged, {len(d['changed'])} changed")
    for doc, c in d["changed"].items():
        if "only_in" in c:
            lines.append(f"  {doc}: only in the {c['only_in']} snapshot")
        elif "error_before" in c:
            lines.append(f"  {doc}: error {c['error_before'] or '-'} → {c['error_after'] or '-'}")
        else:
            warn = "".join([f", new warnings {c['warnings_new']}" if c["warnings_new"] else "",
                            f", warnings gone {c['warnings_gone']}" if c["warnings_gone"] else ""])
            lines.append(f"  {doc}: chunks {c['chunks'][0]} → {c['chunks'][1]} ({c['kept']} kept, "
                         f"{c['removed']} removed, {c['added']} added), tokens {c['tokens'][0]} → {c['tokens'][1]}, "
                         f"characters {c['chars'][0]} → {c['chars'][1]}{warn}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Parser upgrade check: chunk a fixed sample, compare two runs")
    sub = parser.add_subparsers(dest="command", required=True)
    snap = sub.add_parser("snapshot", help="parse and chunk the sample with the installed Docling")
    snap.add_argument("corpus", type=Path)
    snap.add_argument("--files", type=Path, help="the sample: paths relative to the corpus, one per line")
    snap.add_argument("--out", type=Path, required=True)
    cmp = sub.add_parser("diff", help="what changed between two snapshots")
    cmp.add_argument("before", type=Path)
    cmp.add_argument("after", type=Path)
    cmp.add_argument("--out", type=Path, help="the full comparison as JSON")
    args = parser.parse_args()
    match args.command:
        case "snapshot":
            result = snapshot(args.corpus, args.files)
            args.out.write_text(json.dumps(result, indent=1, ensure_ascii=False))
            failed = sum(1 for d in result["documents"].values() if "error" in d)
            print(f"{len(result['documents'])} documents, {failed} failed; docling {result['docling']}")
        case "diff":
            d = diff(json.loads(args.before.read_text()), json.loads(args.after.read_text()))
            if args.out:
                args.out.write_text(json.dumps(d, indent=1, ensure_ascii=False))
            print(_summary(d))


if __name__ == "__main__":
    main()
