"""Ingest a corpus folder into one KB.

    python -m lancy.ingest --corpus-root ../eval/corpus --subset dms --kb dms [--reset] \
        [--manifest ../eval/corpus/dms.manifest.yaml]

`doc` is the path relative to the corpus root, as in the golden sets. With a
corpus manifest, its fixed fields go on each document's chunks
(`lancy.metadata`). A report
with chunk counts, sizes and failures is written to data/ingest-<kb>.json.
"""

import argparse
import asyncio
import hashlib
import json
import logging
import sys
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from haystack import Document
from haystack.document_stores.types import DuplicatePolicy

from lancy import metadata, parsing, quality, search
from lancy.config import settings
from lancy.embedding import document_embedder
from lancy.parsing import SUFFIXES

logger = logging.getLogger("lancy.ingest")


@dataclass
class Prepared:
    """A file ready to be written to the index: its parse, its chunks with
    their embeddings, the character clean-up counts and the quality checks
    (lancy.quality)."""
    parsed: parsing.ParseResult
    chunks: list[Document]
    chars: dict[str, int]
    checks: dict


async def prepare(path: Path, kb: str, doc: str, embedder, meta: dict | None = None,
                  content_hash: str | None = None) -> Prepared:
    """Parse, clean, chunk, check and embed one file; writes nothing, so it
    can be given up at any point. With the file's `content_hash`, a parse in
    the parse cache is read without the file (lancy.parsing.parse)."""
    parsed = await asyncio.to_thread(parsing.parse, path, content_hash)
    chars = parsing.clean(parsed)
    chunks = await asyncio.to_thread(parsing.chunk, parsed, kb, doc, meta)
    if not chunks:
        raise ValueError("no chunks")
    checks = await asyncio.to_thread(quality.check, parsed, chunks, chars, settings().chunk_max_tokens)
    embedded = (await embedder.run_async(documents=chunks))["documents"]
    return Prepared(parsed, embedded, chars, checks)


async def write(chunks: list[Document], kb: str, doc: str, store, os_client) -> None:
    """Replace a document's chunks, never add to them: the new ones are
    written first (chunk IDs are derived from KB, document, position and
    text, so an unchanged chunk overwrites itself), then those of the old
    ones that are not among them are removed. The document never drops out
    of search, and never holds two chunkings at once. Should the write fail,
    only what it added is removed."""
    index = settings().index
    before = await search.chunk_ids(os_client, index, kb, doc)
    new = {c.id for c in chunks}
    try:
        await store.write_documents_async(chunks, policy=DuplicatePolicy.OVERWRITE)
    except BaseException:
        try:
            await search.delete_ids(os_client, index, kb, new - before)
        except Exception:
            logger.warning("rolling back chunks of %s/%s failed", kb, doc, exc_info=True)
        raise
    await search.delete_ids(os_client, index, kb, before - new)


async def index_file(
    path: Path, kb: str, doc: str, store, embedder, os_client, meta: dict | None = None,
    content_hash: str | None = None,
) -> tuple[parsing.ParseResult, list[Document], dict[str, int], dict]:
    """Prepare and write one file; returns the parse, the chunks, the
    character clean-up counts and the quality checks."""
    p = await prepare(path, kb, doc, embedder, meta, content_hash)
    await write(p.chunks, kb, doc, store, os_client)
    return p.parsed, p.chunks, p.chars, p.checks


async def ingest(corpus_root: Path, subset: str, kb: str, reset: bool, manifest_path: Path | None = None) -> int:
    manifest = await asyncio.to_thread(metadata.read_manifest, manifest_path) if manifest_path else {}
    store = search.document_store()
    os_client = search.client()
    embedder = document_embedder()
    try:
        await search.ensure_search_pipelines(os_client)
        await search.ensure_mapping(os_client)
        if reset:
            await store.delete_by_filter_async({"field": "meta.kb", "operator": "==", "value": kb})

        files = sorted(p for p in (corpus_root / subset).rglob("*") if p.suffix.lower() in SUFFIXES)
        report: dict[str, dict] = {}
        failures: dict[str, str] = {}
        seen: dict[str, list[str]] = {}  # content hash: the files with it
        for n, path in enumerate(files, 1):
            doc = path.relative_to(corpus_root).as_posix()
            t0 = time.monotonic()
            twins = seen.setdefault(hashlib.sha256(path.read_bytes()).hexdigest(), [])
            if twins:
                # Indexed anyway, each under its own name; search shows the passages once.
                logger.warning("%s: the same file as %s", doc, ", ".join(twins))
            same_file_as = list(twins)
            twins.append(doc)
            try:
                parsed, chunks, chars, checks = await index_file(path, kb, doc, store, embedder, os_client,
                                                                 manifest.get(doc))
            except Exception as exc:
                logger.exception("%s failed", doc)
                failures[doc] = f"{type(exc).__name__}: {exc}"
                continue
            sizes = [len(c.content) for c in chunks]
            report[doc] = {
                "chunks": len(chunks),
                "parts": len(parsed.parts),
                "skipped_attachments": parsed.skipped,
                "chars_min": min(sizes),
                "chars_max": max(sizes),
                "empty": sum(1 for c in chunks if not c.content.strip()),
                "seconds": round(time.monotonic() - t0, 1),
                # Character clean-up: changed or removed, and kept but counted
                # (private-use glyphs, U+FFFD) as signs of damaged text.
                "chars": chars,
                "checks": checks,
            }
            if same_file_as:
                report[doc]["same_file_as"] = same_file_as
            if parsed.table_seconds:
                report[doc]["table_vlm_seconds"] = parsed.table_seconds
                report[doc]["table_vlm_added_s"] = round(parsed.table_added_s, 1)
                report[doc]["table_vlm_fallbacks"] = parsed.table_fallbacks
                report[doc]["table_vlm_words_fixed"] = parsed.table_words_fixed
            logger.info("[%d/%d] %s: %d chunks, %.1fs", n, len(files), doc, len(chunks), report[doc]["seconds"])

        out = Path("data") / f"ingest-{kb}.json"
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps({"documents": report, "failures": failures}, indent=1, ensure_ascii=False))
        total = sum(r["chunks"] for r in report.values())
        logger.info("%d files, %d chunks, %d failures; report in %s", len(report), total, len(failures), out)
        chars_total: dict[str, int] = {}
        for r in report.values():
            for k, v in r["chars"].items():
                chars_total[k] = chars_total.get(k, 0) + v
        logger.info(
            "characters: %s; %d files affected", chars_total or "clean", sum(1 for r in report.values() if r["chars"])
        )
        warned = Counter(w for r in report.values() for w in r["checks"]["warnings"])
        logger.info("quality checks: %s", dict(warned.most_common()) or "no warnings")
        if table_s :=[s for r in report.values() for s in r.get("table_vlm_seconds", [])]:
            logger.info(
                "VLM tables: %d read, per table median %.1fs, max %.1fs; %.0fs added to the ingest; "
                "%d kept TableFormer's cells; %d words taken from the text layer",
                len(table_s), sorted(table_s)[len(table_s) // 2], max(table_s),
                sum(r.get("table_vlm_added_s", 0) for r in report.values()),
                sum(r.get("table_vlm_fallbacks", 0) for r in report.values()),
                sum(r.get("table_vlm_words_fixed", 0) for r in report.values()),
            )
        for doc, error in failures.items():
            logger.error("FAILED %s: %s", doc, error)
        return 1 if failures else 0
    finally:
        await os_client.close()
        await store.close_async()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus-root", type=Path, required=True)
    parser.add_argument("--subset", required=True)
    parser.add_argument("--kb", required=True)
    parser.add_argument("--reset", action="store_true", help="delete the KB's chunks first")
    parser.add_argument("--manifest", type=Path, help="corpus manifest with the documents' fixed fields")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    sys.exit(asyncio.run(ingest(args.corpus_root, args.subset, args.kb, args.reset, args.manifest)))


if __name__ == "__main__":
    main()
