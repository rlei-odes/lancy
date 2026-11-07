"""Add what the citation viewer reads, page boxes (lancy.parsing.boxes) and
Docling item references (`refs`), to the chunks of a KB indexed before chunks
carried them, without parsing or embedding again.

    python -m lancy.boxes --kb dms [--kb sds ...]

Each document is chunked again from its original (`lancy.intake.original`:
the intake folder, or `CORPUS_ROOT`) through the parse cache; a chunk's ID
follows from its KB, document, part, position and text, so both go onto the
chunk with the same ID, and only those two fields are written. A chunk whose
ID is not found (parsed with other settings since) keeps none; the report
counts those. Run with the parse settings the ingest used: different
ones miss the cache and parse anew, slowly and with other chunk IDs.
"""

import argparse
import asyncio
import logging
import sys

from opensearchpy import AsyncOpenSearch
from opensearchpy.helpers import async_bulk

from lancy import intake, parsing, search
from lancy.config import settings

logger = logging.getLogger("lancy.boxes")


async def _documents(os_client: AsyncOpenSearch, index: str, kb: str) -> list[str]:
    body = {"size": 0, "query": {"term": {"kb": kb}},
            "aggs": {"docs": {"terms": {"field": "doc", "size": search.BROWSE_DOCUMENTS}}}}
    response = await os_client.search(index=index, body=body)
    return sorted(b["key"] for b in response["aggregations"]["docs"]["buckets"])


async def backfill(os_client: AsyncOpenSearch, index: str, kb: str) -> dict[str, int]:
    """Counts: documents done and without their original, chunks updated, of
    them those without boxes (no pages), chunk IDs not found."""
    counts = {"documents": 0, "no_original": 0, "chunks": 0, "no_pages": 0, "not_found": 0}
    for doc in await _documents(os_client, index, kb):
        path = intake.original(kb, doc)
        if path is None:
            counts["no_original"] += 1
            logger.warning("%s: original not found", doc)
            continue
        parsed = await asyncio.to_thread(parsing.parse, path)
        parsing.clean(parsed)
        chunks = await asyncio.to_thread(parsing.chunk, parsed, kb, doc)
        actions = []
        for c in chunks:
            counts["no_pages"] += not c.meta["boxes"]
            actions.append({"_op_type": "update", "_index": index, "_id": c.id,
                            "doc": {"boxes": c.meta["boxes"], "refs": c.meta["refs"]}})
        done, errors = await async_bulk(os_client, actions, raise_on_error=False, refresh=True)
        missing = [e for e in errors if e.get("update", {}).get("status") == 404]
        if len(missing) != len(errors):
            raise RuntimeError(f"{doc}: {len(errors) - len(missing)} updates failed: {errors[:3]}")
        counts["chunks"] += done
        counts["not_found"] += len(missing)
        counts["documents"] += 1
        logger.info("%s: %d chunks, %d not found", doc, done, len(missing))
    return counts


async def main_async(kbs: list[str]) -> int:
    os_client = search.client()
    try:
        await search.ensure_mapping(os_client)
        for kb in kbs:
            counts = await backfill(os_client, settings().index, kb)
            print(kb, counts)
    finally:
        await os_client.close()
    return 0


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--kb", action="append", required=True)
    args = parser.parse_args()
    sys.exit(asyncio.run(main_async(args.kb)))


if __name__ == "__main__":
    main()
