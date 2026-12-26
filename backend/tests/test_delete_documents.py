"""Deleting many documents at once, the list's filter over versions not in
the index, and what a re-index would work from."""

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from lancy import api, auth, clients, filters, intake, originals, parsing, stats
from lancy.config import settings

PASSWORD = "correct horse battery"


class Index:
    """Chunks per `doc`, as far as a bulk delete asks for them."""

    def __init__(self, chunks: dict[str, int]):
        self.chunks = chunks

    @staticmethod
    def _docs(body) -> list[str]:
        kb, docs = body["query"]["bool"]["filter"]
        assert kb == {"term": {"kb": "a"}}
        return docs["terms"]["doc"]

    async def search(self, index, body, params=None):
        return {"aggregations": {"docs": {"buckets": [{"key": d} for d in self._docs(body) if d in self.chunks]}}}

    async def delete_by_query(self, index, body, params=None):
        return {"deleted": sum(self.chunks.pop(d, 0) for d in self._docs(body))}


@pytest.fixture
def kb(app_db, monkeypatch, tmp_path):
    monkeypatch.setenv("INTAKE_DIR", str(tmp_path / "intake"))
    monkeypatch.setenv("ORIGINALS_CACHE_DIR", str(tmp_path / "originals"))
    monkeypatch.setenv("PARSE_CACHE_DIR", str(tmp_path / "parsed"))
    settings.cache_clear()
    client = TestClient(api.app)
    auth.create_local_user("admin", PASSWORD, "Admin", ["qm"], is_admin=True)
    token = client.post("/api/v1/auth/login", json={"username": "admin", "password": PASSWORD}).json()["token"]
    client.cookies.clear()
    client.headers["Authorization"] = f"Bearer {token}"
    client.put("/api/v1/admin/kbs/a", json={"title": "A"})
    return client


def _push(client, doc_id: str, kind: str, revision: str = "A") -> str:
    r = client.put(f"/api/v1/kbs/a/documents/{doc_id}/revisions/{revision}/versions/1",
                   data={"metadata": json.dumps({"document_type": kind})},
                   files={"file": (f"{doc_id}.pdf", f"%PDF {doc_id} {revision}".encode(), "application/pdf")})
    return r.json()["job_id"]


def _doc(doc_id: str, revision: str = "A") -> str:
    return intake.doc_path(doc_id, revision, "1", f"{doc_id}.pdf")


def test_chosen_documents_go_at_once_with_their_jobs(kb, monkeypatch):
    refreshed = []

    async def refresh(os_client, name, doc_id):
        refreshed.append(doc_id)

    monkeypatch.setattr(intake, "refresh", refresh)
    index = Index({_doc("S-1"): 3, _doc("S-1", "B"): 4, _doc("S-2"): 5, "corpus/old.pdf": 6, "corpus/kept.pdf": 7})
    monkeypatch.setattr(clients, "os_client", index)
    jobs = {(d, r): _push(kb, d, "SOP", r) for d, r in (("S-1", "A"), ("S-1", "B"), ("S-2", "A"), ("S-3", "A"), ("S-4", "A"))}
    for key in (("S-1", "A"), ("S-1", "B"), ("S-2", "A")):
        intake.claim_job()
        intake.mark_indexed("a", key[0], key[1], "1", 1, [])
        intake.finish_job(jobs[key], "done")
    intake.db.run(lambda con: con.execute("UPDATE document_version SET current = 1 WHERE status = 'indexed' AND"
                                          " (doc_id, revision) IN (VALUES ('S-1', 'B'), ('S-2', 'A'))"))
    assert intake.claim_job()["id"] == jobs["S-3", "A"]

    r = kb.post("/api/v1/admin/kbs/a/documents/delete",
                json={"docs": [_doc("S-1", "B"), _doc("S-2"), _doc("S-3"), "corpus/old.pdf", "no/such.pdf"]})
    assert r.json() == {"versions": 3, "corpus_documents": 1, "chunks": 15}
    assert index.chunks == {_doc("S-1"): 3, "corpus/kept.pdf": 7}
    status = {(v["doc_id"], v["revision"]): v["status"] for v in intake.list_versions("a")}
    assert status == {("S-1", "A"): "indexed", ("S-1", "B"): "deleted", ("S-2", "A"): "deleted",
                      ("S-3", "A"): "deleted", ("S-4", "A"): "pending"}
    # Only S-1 has another version left to become current.
    assert refreshed == ["S-1"]
    # The running job is told to stop, and its end does not bring the version back.
    job = intake.get_job(jobs["S-3", "A"])
    assert job["state"] == "running" and job["cancel_requested"]
    intake.mark_failed("a", "S-3", "A", "1", "cancelled")
    assert intake.get_version("a", "S-3", "A", "1")["status"] == "deleted"
    [event] = kb.get("/api/v1/admin/events", params={"kind": "admin", "outcome": "documents_deleted"}).json()["events"]
    assert event["username"] == "admin" and event["kb"] == "a" and event["detail"]["versions"] == 3


def test_a_queued_document_deleted_with_others_never_starts(kb, monkeypatch):
    monkeypatch.setattr(clients, "os_client", Index({}))
    first, second = _push(kb, "S-1", "SOP"), _push(kb, "S-2", "8D")
    assert kb.post("/api/v1/admin/kbs/a/documents/delete", json={"docs": [_doc("S-1")]}).json()["versions"] == 1
    assert intake.get_job(first)["state"] == "cancelled" and intake.claim_job()["id"] == second


def test_only_an_admin_deletes_many(kb):
    auth.create_local_user("reader", PASSWORD, "Reader", ["qm"], is_admin=False)
    token = kb.post("/api/v1/auth/login", json={"username": "reader", "password": PASSWORD}).json()["token"]
    kb.cookies.clear()
    r = kb.post("/api/v1/admin/kbs/a/documents/delete", json={"docs": ["x"]}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 403


def test_the_filtered_list_includes_queued_and_failed_versions(kb, monkeypatch):
    kb.put("/api/v1/admin/kbs/a/filters", json={"filters": [{"field": "document_type"}]})
    for doc_id, kind in (("S-1", "SOP"), ("S-2", "SOP"), ("S-3", "8D"), ("S-4", "SOP")):
        _push(kb, doc_id, kind)
    intake.mark_indexed("a", "S-1", "A", "1", 1, [])
    intake.mark_failed("a", "S-4", "A", "1", "no chunks")

    async def indexed(os_client, index, name, clauses, limit=None, after=None):
        assert clauses == [{"terms": {"document_type": ["SOP"]}}]
        return [{"doc": _doc("S-1"), "chunks": 1}], None

    monkeypatch.setattr(stats, "indexed_documents", indexed)
    listed = kb.get("/api/v1/kbs/a/documents", params={"filters": json.dumps({"document_type": ["SOP"]})}).json()
    assert [(v["doc_id"], v["status"]) for v in listed] == [("S-1", "indexed"), ("S-2", "pending"), ("S-4", "failed")]


@pytest.mark.parametrize("wanted,expected", [
    ({"document_type": ["SOP", "8D"]}, True),
    ({"document_type": ["8D"]}, False),
    ({"extra.plant.site": ["Thun"]}, True),
    ({"extra.plant.site": ["Bern"]}, False),
    ({"detected_language": ["de"]}, False),  # not known before indexing
    ({"document_released_at": filters.DateFilter(years=[2025])}, True),
    ({"document_released_at": filters.DateFilter(from_=date(2025, 5, 16))}, False),
    ({"document_created_at": filters.DateFilter(years=[2025])}, False),
    ({"document_type": ["SOP"], "extra.plant.site": ["Bern"]}, False),
])
def test_pushed_metadata_is_matched_as_the_index_does(wanted, expected):
    metadata = {"document_type": "SOP", "document_released_at": "2025-05-15", "plant": {"site": "Thun"}}
    assert filters.matches(metadata, wanted) is expected


def test_the_reindex_preview_says_where_each_version_comes_from(kb, monkeypatch):
    for doc_id in ("P", "F", "C", "D", "M"):
        _push(kb, doc_id, "SOP")
        intake.mark_indexed("a", doc_id, "A", "1", 1, [], profile=parsing.profile() if doc_id == "F" else {"docling": "old"})
    versions = {v["doc_id"]: v for v in intake.list_versions("a")}
    path = lambda d: intake.file_path("a", d, "A", "1", f"{d}.pdf")  # noqa: E731
    # P: parse cached, file gone. F: file kept. C: in the originals cache. D: only at the DMS. M: nowhere.
    settings().parse_cache_dir.mkdir()
    (settings().parse_cache_dir / f"{parsing._key(versions['P']['content_hash'], '.pdf')}.json").write_text("{}")
    originals.keep(path("C"), versions["C"]["content_hash"], "C.pdf")
    for d in ("P", "D", "M"):
        path(d).unlink()
    intake.db.run(lambda con: con.execute("UPDATE document_version SET source_ref = 'r' WHERE doc_id = 'D'"))
    intake.db.run(lambda con: con.execute("UPDATE kb SET document_source = 'dms' WHERE name = 'a'"))
    monkeypatch.setattr(originals, "sources", lambda: {"dms": object()})
    assert kb.get("/api/v1/admin/kbs/a/reindex").json() == {
        "outdated": {"parsed": 1, "file": 1, "fetch": 1, "missing": 1},
        "all": {"parsed": 1, "file": 2, "fetch": 1, "missing": 1}}
