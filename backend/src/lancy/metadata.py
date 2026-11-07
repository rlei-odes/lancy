"""Fill in document metadata on a KB's indexed chunks, without parsing or
embedding again.

    python -m lancy.metadata --kb dms2-all [--manifest ../eval/corpus/dms.manifest.yaml]

Sets `detected_language` per part from the chunks' text, for every KB; and,
with a corpus manifest, the fixed fields it names (`MANIFEST_FIELDS`) on each
of its documents' chunks. A corpus manifest lists documents by their
corpus-relative `doc`; the corpus ingest reads the same file (`--manifest`).
Its DMS number and revision are not set: on chunks they mark a pushed
document, whose versions the intake decides.

The language is detected on the stored chunk text, which carries the
heading path; at ingest it is detected on the text without it. Both name the
same language unless a part is mostly headings.
"""

import argparse
import asyncio
import logging
import sys
from collections import Counter
from pathlib import Path

import yaml
from opensearchpy import AsyncOpenSearch
from opensearchpy.helpers import async_scan

from lancy import intake, parsing, search
from lancy.config import settings

logger = logging.getLogger("lancy.metadata")

# Corpus manifest keys (eval/render_dms.py) and the fixed fields they fill.
MANIFEST_FIELDS = {
    "title": "title",
    "doc_type": "document_type",
    "status": "status",
    "lang": "language",
    "date": "document_released_at",
}


def read_manifest(path: Path) -> dict[str, dict]:
    """The fixed fields per corpus document, by `doc`. Blocking."""
    documents = yaml.safe_load(path.read_text())["documents"]
    return {d["doc"]: {field: str(d[key]) for key, field in MANIFEST_FIELDS.items() if d.get(key) is not None}
            for d in documents}


async def backfill(os_client: AsyncOpenSearch, kb: str, manifest: dict[str, dict] | None) -> dict:
    """Set the fields on the KB's chunks; returns counts for the log."""
    index = settings().index
    texts: dict[tuple[str, str], list[str]] = {}
    async for hit in async_scan(os_client, index=index, query={
        "query": {"term": {"kb": kb}}, "_source": ["doc", "part", "content"], "sort": ["_doc"],
    }):
        source = hit["_source"]
        texts.setdefault((source["doc"], source.get("part") or ""), []).append(source["content"])
    if not texts:
        raise ValueError(f"KB {kb} has no chunks")

    languages: Counter = Counter()
    docs = {doc for doc, _ in texts}
    for (doc, part), contents in sorted(texts.items()):
        fields = {"detected_language": await asyncio.to_thread(parsing.part_language, contents)}
        languages[fields["detected_language"]] += 1
        if manifest and doc in manifest:
            fields |= manifest[doc]
        intake._checked("set metadata", await os_client.update_by_query(
            index=index,
            body={
                "query": {"bool": {"filter": [{"term": {"kb": kb}}, {"term": {"doc": doc}}, {"term": {"part": part}}]}},
                "script": {"source": "ctx._source.putAll(params.fields)", "params": {"fields": fields}},
            },
            params={"refresh": "true"},
        ))
    return {
        "documents": len(docs),
        "parts": len(texts),
        "languages": dict(languages.most_common()),
        "with_manifest": len(docs & set(manifest)) if manifest else 0,
        "not_in_manifest": len(docs - set(manifest)) if manifest else None,
        "not_in_kb": len(set(manifest) - docs) if manifest else None,
    }


async def main(kb: str, manifest_path: Path | None) -> int:
    manifest = await asyncio.to_thread(read_manifest, manifest_path) if manifest_path else None
    os_client = search.client()
    try:
        await search.ensure_mapping(os_client)
        counts = await backfill(os_client, kb, manifest)
    finally:
        await os_client.close()
    logger.info("%s: %s", kb, counts)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--kb", required=True)
    parser.add_argument("--manifest", type=Path, help="corpus manifest with the documents' fixed fields")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    sys.exit(asyncio.run(main(args.kb, args.manifest)))
