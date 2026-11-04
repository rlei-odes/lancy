"""The DMS intake flow against OpenSearch (service): two revisions, invalid
and valid again, delete earlier versions on push, delete. Every chunk is
flushed before the next step, as chunks indexed days earlier are."""

import asyncio

import pytest
from haystack import Document

from lancy import db, intake, search
from lancy.config import settings

pytestmark = pytest.mark.service

KB = "t"
DOC = "SPEC-1"


async def _index(store, os_client, revision: str, version: str, delete_previous: bool = False) -> dict | None:
    """Push a version and do what the worker does: chunks written with the
    version's metadata, then the job reported indexed. Returns the current
    version."""
    filename = f"Spec_Rev{revision}.pdf"
    job_id = await asyncio.to_thread(
        intake.push, KB, DOC, revision, version, filename, f"{revision}/{version}".encode(), {"title": "Spec"},
        delete_previous,
    )
    job = await asyncio.to_thread(intake.claim_job)
    assert job["id"] == job_id
    meta = {"kb": KB, "doc": intake.doc_path(DOC, revision, version, filename),
            **intake.chunk_meta(DOC, revision, version, {"title": "Spec"})}
    chunks = [
        Document(content=f"Klingenhärte Rev {revision} Version {version} chunk {i}",
                 embedding=[1.0] * settings().embed_dim, meta={**meta, "chunk_index": i})
        for i in range(2)
    ]
    await store.write_documents_async(chunks)
    await os_client.indices.flush(index=settings().index)
    current = await intake.complete_job(os_client, job, len(chunks), [])
    await os_client.indices.flush(index=settings().index)
    return current


async def _found(os_client, include_superseded: bool = False) -> dict[str, tuple[bool, bool]]:
    """The versions search returns, as "revision/version" with their
    (superseded, invalid) marks."""
    retriever = search.HybridRetriever(os_client, settings().index, "lancy-minmax")
    documents = (await retriever.run_async(
        query="Klingenhärte", query_embedding=[1.0] * settings().embed_dim, kbs=[KB], top_k=50,
        include_superseded=include_superseded,
    ))["documents"]
    return {f"{d.meta['revision']}/{d.meta['version']}": (bool(d.meta.get("superseded")), bool(d.meta.get("invalid")))
            for d in documents}


def _status() -> dict[str, tuple[str, bool]]:
    return {f"{v['revision']}/{v['version']}": (v["status"], v["current"]) for v in intake.list_versions(KB, DOC)}


def test_intake_flow_on_flushed_chunks(test_index):
    async def run():
        await db.init()
        store = search.document_store()
        os_client = search.client()
        try:
            await search.ensure_search_pipelines(os_client)

            # Rev B, then Rev C: C is current, B only on request, marked superseded.
            await _index(store, os_client, "B", "1")
            assert await _found(os_client) == {"B/1": (False, False)}
            current = await _index(store, os_client, "C", "1")
            assert (current["revision"], current["version"]) == ("C", "1")
            assert await _found(os_client) == {"C/1": (False, False)}
            assert await _found(os_client, include_superseded=True) == {"B/1": (True, False), "C/1": (False, False)}

            # C set invalid: B is current again; C only on request, marked invalid.
            await asyncio.to_thread(intake.set_invalid, KB, DOC, "C", "1", True)
            await intake.refresh(os_client, KB, DOC)
            assert await _found(os_client) == {"B/1": (False, False)}
            assert await _found(os_client, include_superseded=True) == {"B/1": (False, False), "C/1": (True, True)}
            assert _status() == {"B/1": ("indexed", True), "C/1": ("invalid", False)}

            # C valid again.
            await asyncio.to_thread(intake.set_invalid, KB, DOC, "C", "1", False)
            await intake.refresh(os_client, KB, DOC)
            assert await _found(os_client) == {"C/1": (False, False)}

            # C/2 deletes the earlier versions once indexed: their chunks are
            # gone, their rows stay as tombstones.
            await _index(store, os_client, "C", "2", delete_previous=True)
            assert await _found(os_client, include_superseded=True) == {"C/2": (False, False)}
            assert _status() == {"B/1": ("deleted", False), "C/1": ("deleted", False), "C/2": ("indexed", True)}

            # The document deleted: nothing found, every row a tombstone.
            assert await intake.delete(os_client, KB, DOC) == 1
            assert await _found(os_client, include_superseded=True) == {}
            assert {s for s, _ in _status().values()} == {"deleted"}
        finally:
            await os_client.close()
            await store.close_async()

    asyncio.run(run())
