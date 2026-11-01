"""Ingest a corpus folder into one KB.

    python -m lancy.ingest --corpus-root ../eval/corpus --subset dms --kb dms [--reset]

`doc` is the path relative to the corpus root, as in the golden sets. A report
with chunk counts, sizes and failures is written to data/ingest-<kb>.json.
"""

import argparse
import asyncio
import json
import logging
import sys
import time
from pathlib import Path

from haystack.document_stores.types import DuplicatePolicy

from lancy import parsing, search
from lancy.embedding import document_embedder

logger = logging.getLogger("lancy.ingest")

SUFFIXES = {".pdf", ".docx", ".xlsx", ".eml", ".md"}


async def ingest(corpus_root: Path, subset: str, kb: str, reset: bool) -> int:
    store = search.document_store()
    os_client = search.client()
    embedder = document_embedder()
    try:
        await search.ensure_search_pipelines(os_client)
        if reset:
            await store.delete_by_filter_async({"field": "meta.kb", "operator": "==", "value": kb})

        files = sorted(p for p in (corpus_root / subset).rglob("*") if p.suffix.lower() in SUFFIXES)
        report: dict[str, dict] = {}
        failures: dict[str, str] = {}
        for n, path in enumerate(files, 1):
            doc = path.relative_to(corpus_root).as_posix()
            t0 = time.monotonic()
            try:
                parsed = await asyncio.to_thread(parsing.parse, path)
                chunks = await asyncio.to_thread(parsing.chunk, parsed, kb, doc)
                if not chunks:
                    raise ValueError("no chunks")
                embedded = (await embedder.run_async(documents=chunks))["documents"]
                await store.write_documents_async(embedded, policy=DuplicatePolicy.OVERWRITE)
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
            }
            logger.info("[%d/%d] %s: %d chunks, %.1fs", n, len(files), doc, len(chunks), report[doc]["seconds"])

        out = Path("data") / f"ingest-{kb}.json"
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps({"documents": report, "failures": failures}, indent=1, ensure_ascii=False))
        total = sum(r["chunks"] for r in report.values())
        logger.info("%d files, %d chunks, %d failures; report in %s", len(report), total, len(failures), out)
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
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    sys.exit(asyncio.run(ingest(args.corpus_root, args.subset, args.kb, args.reset)))


if __name__ == "__main__":
    main()
