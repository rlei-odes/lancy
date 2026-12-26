"""The DMS intake against OpenSearch (service).

The flow: two revisions, invalid and valid again, delete earlier versions on
push, delete; every chunk is flushed before the next step, as chunks indexed
days earlier are. The endpoints: pushes with a service token, the worker's
side with WORKER_TOKEN (same file again, cancel, failed and indexed jobs)."""

import asyncio
import io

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
    job_id = (await asyncio.to_thread(
        intake.push, KB, DOC, revision, version, filename, io.BytesIO(f"{revision}/{version}".encode()),
        {"title": "Spec"}, delete_previous,
    )).job_id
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
            before = {f"{v['revision']}/{v['version']}": v["updated_at"] for v in intake.list_versions(KB, DOC)}
            await asyncio.to_thread(intake.set_invalid, KB, DOC, "C", "1", True)
            await intake.refresh(os_client, KB, DOC)
            # Both changed: C its status, B its current flag.
            after = {f"{v['revision']}/{v['version']}": v["updated_at"] for v in intake.list_versions(KB, DOC)}
            assert after["B/1"] > before["B/1"] and after["C/1"] > before["C/1"]
            assert [v["revision"] for v in intake.list_versions(KB, current=True)] == ["B"]
            assert await _found(os_client) == {"B/1": (False, False)}
            assert await _found(os_client, include_superseded=True) == {"B/1": (False, False), "C/1": (True, True)}
            assert _status() == {"B/1": ("indexed", True), "C/1": ("invalid", False)}

            # C valid again.
            await asyncio.to_thread(intake.set_invalid, KB, DOC, "C", "1", False)
            await intake.refresh(os_client, KB, DOC)
            assert await _found(os_client) == {"C/1": (False, False)}

            # New metadata for C/1 without a new file: set on its chunks, the
            # fixed fields left out removed, the version flags kept.
            n = await intake.update_metadata(os_client, KB, DOC, "C", "1",
                                             {"status": "released", "plant": {"site": "W1"}, "related": ["SPEC-0"]})
            assert n == 2
            hits = (await os_client.search(index=settings().index, body={
                "query": intake._version_query(KB, DOC, "C", "1")}))["hits"]["hits"]
            sources = [h["_source"] for h in hits]
            assert all(x["status"] == "released" and "title" not in x and x["extra"] == {"plant": {"site": "W1"}}
                       and x["related"] == ["SPEC-0"] and x["superseded"] is False for x in sources)
            assert await _found(os_client) == {"C/1": (False, False)}
            assert intake.related_to(KB, DOC) == ["SPEC-0"]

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


def test_intake_endpoints(test_index, monkeypatch):
    """The push and job endpoints with a service token, and the worker's side
    over the internal endpoints with WORKER_TOKEN: the same file again, a
    cancel while queued, a failed job, an indexed one."""
    from fastapi.testclient import TestClient

    from lancy import api, events, kbs, tokens

    monkeypatch.setenv("WORKER_TOKEN", "worker-secret")
    settings.cache_clear()
    path = f"/api/v1/kbs/{KB}/documents/{DOC}/revisions/C/versions/1"
    worker = {"Authorization": "Bearer worker-secret"}

    def push(data: bytes, headers):
        return client.put(path, headers=headers, files={"file": ("Spec_RevC.pdf", data)},
                          data={"metadata": '{"title": "Spec", "department": "QM"}'})

    with TestClient(api.app) as client:
        kbs.register(KB, "Test")
        token = tokens.create("test", False, [KB], ["documents:read", "documents:write"], None)[1]
        service = {"Authorization": f"Bearer {token}"}

        # Queued; the same file again is the same job; a cancel ends it.
        job = push(b"one", service).json()["job_id"]
        assert push(b"one", service).json()["job_id"] == job
        assert client.post(f"/api/v1/jobs/{job}/cancel", headers=service).json()["state"] == "cancelled"
        assert client.get(f"/api/v1/kbs/{KB}/documents", headers=service).json()[0]["error"] == "cancelled"

        # The worker's endpoints take only the worker token.
        job = push(b"one", service).json()["job_id"]
        assert client.post("/api/v1/internal/jobs/claim").status_code == 401
        assert client.post("/api/v1/internal/jobs/claim", headers=service).status_code == 401
        claimed = client.post("/api/v1/internal/jobs/claim", headers=worker).json()
        assert claimed["job"]["id"] == job and claimed["version"]["metadata"]["department"] == "QM"
        assert client.post("/api/v1/internal/jobs/claim", headers=worker).status_code == 204
        client.post(f"/api/v1/internal/jobs/{job}/failed", headers=worker, json={"error": "ValueError: no chunks"})
        assert client.get(f"/api/v1/jobs/{job}", headers=service).json()["state"] == "failed"
        version = client.get(f"/api/v1/kbs/{KB}/documents", headers=service).json()[0]
        assert (version["status"], version["error"]) == ("failed", "ValueError: no chunks")

        # Indexed: the worker writes the chunks, then reports; the version is
        # current, and the same file again changes nothing.
        job = push(b"two", service).json()["job_id"]
        claimed = client.post("/api/v1/internal/jobs/claim", headers=worker).json()

        async def write_chunks():
            store = search.document_store()
            meta = {"kb": KB, "doc": intake.doc_path(DOC, "C", "1", "Spec_RevC.pdf"),
                    **intake.chunk_meta(DOC, "C", "1", claimed["version"]["metadata"])}
            await store.write_documents_async(
                [Document(content="Klingenhärte", embedding=[1.0] * settings().embed_dim, meta=meta)])
            await store.close_async()

        asyncio.run(write_chunks())
        r = client.post(f"/api/v1/internal/jobs/{job}/indexed", headers=worker, json={"chunks": 1, "related": []})
        assert r.json()["current"] == {"revision": "C", "version": "1"}
        assert push(b"two", service).status_code == 200 and push(b"two", service).json()["unchanged"]
        assert client.post(f"/api/v1/internal/jobs/{job}/indexed", headers=worker,
                           json={"chunks": 1, "related": []}).status_code == 409
        version = client.get(f"/api/v1/kbs/{KB}/documents", headers=service).json()[0]
        assert (version["status"], version["current"], version["chunks"]) == ("indexed", True, 1)

        # Each outcome is in the event log, newest first.
        logged = events.query(kind="ingest")["events"]
        assert [(e["outcome"], e["kb"], e["subject"]) for e in logged] == [
            ("indexed", KB, f"{DOC}/C/1"), ("failed", KB, f"{DOC}/C/1"), ("cancelled", KB, f"{DOC}/C/1")]
        assert logged[0]["detail"]["chunks"] == 1 and logged[0]["detail"]["filename"] == "Spec_RevC.pdf"
        assert logged[0]["detail"]["bytes"] == 3 and logged[0]["detail"]["duration_ms"] >= 0
        assert logged[1]["detail"]["error"] == "ValueError: no chunks"
    settings.cache_clear()


def test_a_fresh_deployment_reads_an_empty_index(test_index):
    """Before the first document: the startup creates the index (twice is
    fine, as the API and the worker both do it), and the reads behind the
    explorer and the statistics find nothing rather than fail."""
    from lancy import stats

    async def run():
        os_client = search.client()
        try:
            await search.ensure_mapping(os_client)
            await search.ensure_mapping(os_client)
            assert (await search.browse(os_client, test_index, KB, None, None, 0, 10))["total"] == 0
            assert (await search.find_documents(os_client, test_index, KB, "Spec"))["total"] == 0
            await stats.index_overview(os_client, test_index)
            await stats.kb_stats(os_client, test_index, KB)
        finally:
            await os_client.close()

    asyncio.run(run())


def test_the_indexed_list_pages_past_any_number_of_documents(test_index, monkeypatch):
    from lancy import stats

    async def run():
        store = search.document_store()
        os_client = search.client()
        try:
            await store.write_documents_async([
                Document(content=f"Dokument {i}", embedding=[1.0] * settings().embed_dim,
                         meta={"kb": KB, "doc": f"d{i:02}.pdf", "chunk_index": c})
                for i in range(5) for c in range(i % 2 + 1)
            ])
            await os_client.indices.refresh(index=settings().index)
            # Pages of the composite aggregation smaller than the KB: all read.
            monkeypatch.setattr(stats, "PAGE_DOCUMENTS", 2)
            every, following = await stats.indexed_documents(os_client, settings().index, KB)
            assert [d["doc"] for d in every] == [f"d{i:02}.pdf" for i in range(5)] and following is None
            assert [d["chunks"] for d in every] == [1, 2, 1, 2, 1]
            first, following = await stats.indexed_documents(os_client, settings().index, KB, limit=3)
            assert [d["doc"] for d in first] == ["d00.pdf", "d01.pdf", "d02.pdf"] and following == "d02.pdf"
            rest, following = await stats.indexed_documents(os_client, settings().index, KB, limit=3,
                                                            after="d02.pdf")
            assert [d["doc"] for d in rest] == ["d03.pdf", "d04.pdf"] and following is None
        finally:
            await os_client.close()
            await store.close_async()

    asyncio.run(run())


def test_a_document_indexed_again_holds_one_set_of_chunks(test_index, tmp_path):
    """index_file replaces a document's chunks: changed text leaves no old
    chunk behind, unchanged text overwrites itself, and a write that fails
    takes back only what it added."""
    from haystack import component

    from lancy.ingest import index_file

    @component
    class Embedder:
        @component.output_types(documents=list[Document])
        def run(self, documents: list[Document]):
            raise NotImplementedError

        @component.output_types(documents=list[Document])
        async def run_async(self, documents: list[Document]):
            return {"documents": [Document(id=d.id, content=d.content, meta=d.meta,
                                           embedding=[1.0] * settings().embed_dim) for d in documents]}

    path = tmp_path / "pa.md"

    async def run():
        store = search.document_store()
        os_client = search.client()
        try:
            await search.ensure_mapping(os_client)
            path.write_text("# Zweck\n\nSichtprüfung.\n\n# Grenzwerte\n\nKratzer bis 0,5 mm.\n", encoding="utf-8")
            _, first, _, _ = await index_file(path, KB, "pa.md", store, Embedder(), os_client)
            path.write_text("# Zweck\n\nSichtprüfung.\n\n# Grenzwerte\n\nKratzer bis 0,3 mm.\n", encoding="utf-8")
            _, second, _, _ = await index_file(path, KB, "pa.md", store, Embedder(), os_client)
            await os_client.indices.refresh(index=settings().index)
            held = await search.chunk_ids(os_client, settings().index, KB, "pa.md")
            assert held == {c.id for c in second} and len(held) == len(first)
            assert {c.id for c in first} & held  # the unchanged section kept its chunk

            # A write that fails: the new chunks go, the old ones stay.
            path.write_text("# Zweck\n\nNeu.\n", encoding="utf-8")

            class Failing:
                async def write_documents_async(self, documents, policy):
                    await store.write_documents_async(documents[:1], policy=policy)
                    raise RuntimeError("bulk write cut off")

            with pytest.raises(RuntimeError):
                await index_file(path, KB, "pa.md", Failing(), Embedder(), os_client)
            await os_client.indices.refresh(index=settings().index)
            assert await search.chunk_ids(os_client, settings().index, KB, "pa.md") == held
        finally:
            await os_client.close()
            await store.close_async()

    asyncio.run(run())


def test_deleting_many_documents_leaves_the_others_and_a_new_current_version(test_index):
    async def run():
        await db.init()
        store, os_client = search.document_store(), search.client()
        try:
            await search.ensure_search_pipelines(os_client)
            await _index(store, os_client, "B", "1")
            await _index(store, os_client, "C", "1")
            await store.write_documents_async([Document(content="Klingenhärte im Korpus", embedding=[1.0] * settings().embed_dim,
                                                        meta={"kb": KB, "doc": "corpus/old.pdf", "chunk_index": 0})])
            await os_client.indices.flush(index=settings().index)
            gone = [intake.doc_path(DOC, "C", "1", "Spec_RevC.pdf"), "corpus/old.pdf"]
            assert await intake.delete_documents(os_client, KB, gone) == {"versions": 1, "corpus_documents": 1, "chunks": 3}
            # B is current again, in the records and in search.
            assert _status() == {"B/1": ("indexed", True), "C/1": ("deleted", False)}
            assert await _found(os_client) == {"B/1": (False, False)}
        finally:
            await os_client.close()
            await store.close_async()

    asyncio.run(run())
