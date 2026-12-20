"""Files in and out, offline: which pushed file types the intake accepts, and
how the citation viewer serves an original (only a PDF inline); intake jobs
the ingest worker left behind, and its retries while the API is away."""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from lancy import api, auth, clients, intake, search, worker
from lancy.config import settings

PASSWORD = "correct horse battery"


@pytest.fixture
def admin(app_db, monkeypatch, tmp_path):
    """An admin who reads KB `a`, and an intake folder with two of its originals."""
    monkeypatch.setenv("INTAKE_DIR", str(tmp_path / "intake"))
    settings.cache_clear()
    for name in ("Spec.pdf", "Notes.html"):
        path = tmp_path / "intake" / "a" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"<script>alert(1)</script>")

    async def has_document(os_client, index, kb, doc):
        return True

    monkeypatch.setattr(search, "has_document", has_document)
    monkeypatch.setattr(clients, "os_client", None)
    client = TestClient(api.app)
    auth.create_local_user("admin", PASSWORD, "Admin", ["qm"], is_admin=True)
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": PASSWORD})
    client.cookies.clear()
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    client.put("/api/v1/admin/kbs/a", json={"title": "A"}, headers=headers)
    client.put("/api/v1/admin/kbs/a/groups", json={"groups": ["qm"]}, headers=headers)
    return client, headers


def test_only_a_pdf_original_is_shown_inline(admin):
    client, headers = admin
    pdf = client.get("/api/v1/kbs/a/file", params={"doc": "Spec.pdf"}, headers=headers)
    assert pdf.status_code == 200
    assert pdf.headers["content-disposition"].startswith("inline")
    assert pdf.headers["x-content-type-options"] == "nosniff"

    html = client.get("/api/v1/kbs/a/file", params={"doc": "Notes.html"}, headers=headers)
    assert html.status_code == 200
    assert html.headers["content-disposition"].startswith("attachment")
    assert html.headers["content-security-policy"] == "sandbox"

    saved = client.get("/api/v1/kbs/a/file", params={"doc": "Spec.pdf", "download": "true"}, headers=headers)
    assert saved.headers["content-disposition"].startswith("attachment")


def test_a_push_of_an_unsupported_file_type_is_refused(admin):
    client, headers = admin
    r = client.put("/api/v1/kbs/a/documents/SPEC-1/revisions/C/versions/1",
                   files={"file": ("page.html", b"<script></script>", "text/html")}, headers=headers)
    assert r.status_code == 415


def test_a_kb_name_that_is_not_a_folder_is_refused(admin):
    client, headers = admin
    assert client.put("/api/v1/admin/kbs/%2E%2E", json={"title": "x"}, headers=headers).status_code == 422


def test_a_push_is_stored_whole_and_capped_in_size(admin, monkeypatch, tmp_path):
    client, headers = admin
    url = "/api/v1/kbs/a/documents/SPEC-1/revisions/C/versions/1"
    data = b"%PDF-1.7 " + bytes(range(256)) * 4096
    r = client.put(url, files={"file": ("Spec.pdf", data, "application/pdf")}, headers=headers)
    assert r.status_code == 202, r.text
    stored = [p for p in (tmp_path / "intake" / "a").rglob("*") if p.is_file() and "SPEC-1" in p.parts]
    assert [p.name for p in stored] == ["Spec.pdf"] and stored[0].read_bytes() == data

    monkeypatch.setenv("MAX_UPLOAD_MB", "0")
    settings.cache_clear()
    r = client.put(url.replace("/1", "/2"), files={"file": ("Spec.pdf", data, "application/pdf")}, headers=headers)
    assert r.status_code == 413


def test_a_failed_push_write_leaves_no_part_file(admin, monkeypatch, tmp_path):
    import io

    def fail_copy(src, dst, length=0):
        dst.write(b"partial")
        raise OSError("no space left on device")

    monkeypatch.setattr(intake.shutil, "copyfileobj", fail_copy)
    with pytest.raises(OSError, match="no space left"):
        intake.push("a", "SPEC-2", "A", "1", "Spec.pdf", io.BytesIO(b"%PDF data"), {}, False)
    assert not list((tmp_path / "intake" / "a" / "SPEC-2").rglob("*.part"))
    assert not list((tmp_path / "intake" / "a" / "SPEC-2").rglob("Spec.pdf"))


def test_jobs_left_running_by_a_stopped_worker_are_failed(admin, monkeypatch):
    client, headers = admin
    monkeypatch.setenv("WORKER_TOKEN", "worker-secret")
    settings.cache_clear()
    removed = []

    async def delete_chunks(os_client, kb, doc_id, revision=None, version=None):
        removed.append((kb, doc_id, revision, version))

    async def refresh(os_client, kb, doc_id):
        return None

    monkeypatch.setattr(intake, "delete_chunks", delete_chunks)
    monkeypatch.setattr(intake, "refresh", refresh)
    w = {"Authorization": "Bearer worker-secret"}
    url = "/api/v1/kbs/a/documents/SPEC-1/revisions/C/versions/1"
    job = client.put(url, files={"file": ("Spec.pdf", b"%PDF one", "application/pdf")}, headers=headers).json()["job_id"]
    assert client.post("/api/v1/internal/jobs/claim", headers=w).json()["job"]["id"] == job

    assert client.post("/api/v1/internal/jobs/interrupted", headers=w).json() == {"failed": 1}
    assert removed == [("a", "SPEC-1", "C", "1")]
    state = client.get(f"/api/v1/jobs/{job}", headers=headers).json()
    assert state["state"] == "failed" and state["error"].startswith("interrupted")
    # A step of a job no longer running, or of none, tells the worker to stop.
    assert client.post(f"/api/v1/internal/jobs/{job}/step", headers=w, json={"step": "indexing"}).json() == {"cancel": True}
    assert client.post("/api/v1/internal/jobs/nope/step", headers=w, json={"step": "indexing"}).json() == {"cancel": True}
    # The same file pushed again is a new job.
    again = client.put(url, files={"file": ("Spec.pdf", b"%PDF one", "application/pdf")}, headers=headers).json()
    assert again["job_id"] not in (None, job)



def test_an_indexed_job_keeps_its_quality_checks(admin, monkeypatch):
    client, headers = admin
    monkeypatch.setenv("WORKER_TOKEN", "worker-secret")
    settings.cache_clear()

    async def refresh(os_client, kb, doc_id):
        return None

    monkeypatch.setattr(intake, "refresh", refresh)
    w = {"Authorization": "Bearer worker-secret"}
    url = "/api/v1/kbs/a/documents/SPEC-1/revisions/C/versions/1"
    job = client.put(url, files={"file": ("Spec.pdf", b"%PDF one", "application/pdf")}, headers=headers).json()["job_id"]
    client.post("/api/v1/internal/jobs/claim", headers=w)
    checks = {"cells_missing": 2, "samples": {"cells_missing": ["15.04.2026"]}, "warnings": ["cells_missing"]}
    r = client.post(f"/api/v1/internal/jobs/{job}/indexed", headers=w, json={"chunks": 3, "related": [], "checks": checks})
    assert r.status_code == 200
    [version] = client.get("/api/v1/kbs/a/documents", headers=headers).json()
    assert version["checks"] == checks
    # The event names the warnings, never the samples (document text).
    [event] = [e for e in client.get("/api/v1/admin/events", params={"kind": "ingest"}, headers=headers).json()["events"]
               if e["outcome"] == "indexed"]
    assert event["detail"]["warnings"] == ["cells_missing"] and "samples" not in event["detail"]

def test_the_worker_reports_a_failed_job_through_api_errors(monkeypatch):
    monkeypatch.setattr(worker, "RETRY_S", 0)
    answers = iter([503, 502, 200])
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(next(answers), json={"state": "failed"})

    async def run():
        async with httpx.AsyncClient(base_url="http://api/api/v1", transport=httpx.MockTransport(handler)) as client:
            await worker._report_failed(client, "j1", "ValueError: x", False)

    asyncio.run(run())
    assert calls == ["/api/v1/internal/jobs/j1/failed"] * 3


def test_the_worker_reports_an_indexed_job_through_api_errors(monkeypatch):
    monkeypatch.setattr(worker, "RETRY_S", 0)
    answers = iter([503, 502, 200])
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(next(answers), json={"current": {"revision": "C", "version": "1"}})

    async def run():
        async with httpx.AsyncClient(base_url="http://api/api/v1", transport=httpx.MockTransport(handler)) as client:
            return await worker._report_indexed(client, "j1", 4, [], {"warnings": []}, {})

    assert asyncio.run(run()) == {"revision": "C", "version": "1"}
    assert calls == ["/api/v1/internal/jobs/j1/indexed"] * 3

    calls.clear()

    def conflict(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(409, json={"detail": "no running job with this ID"})

    async def run_conflict():
        async with httpx.AsyncClient(base_url="http://api/api/v1", transport=httpx.MockTransport(conflict)) as client:
            await worker._report_indexed(client, "j1", 4, [], {"warnings": []}, {})

    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(run_conflict())
    assert calls == ["/api/v1/internal/jobs/j1/indexed"]


class _UpdatingIndex:
    """Records the metadata updates on chunks."""

    def __init__(self):
        self.updates = []

    async def update_by_query(self, index, body, params):
        self.updates.append((body["query"], body["script"]["params"]["fields"]))
        return {"updated": 4}


def test_the_same_file_with_new_metadata_updates_the_metadata_only(admin, monkeypatch):
    client, headers = admin
    monkeypatch.setenv("WORKER_TOKEN", "worker-secret")
    settings.cache_clear()
    index = _UpdatingIndex()
    monkeypatch.setattr(clients, "os_client", index)

    async def refresh(os_client, kb, doc_id):
        return None

    monkeypatch.setattr(intake, "refresh", refresh)
    w = {"Authorization": "Bearer worker-secret"}
    url = "/api/v1/kbs/a/documents/SOP-7/revisions/C/versions/1"

    def push(metadata: dict):
        return client.put(url, files={"file": ("SOP.pdf", b"%PDF sop", "application/pdf")},
                          data={"metadata": json.dumps(metadata)}, headers=headers)

    def version():
        [v] = client.get("/api/v1/kbs/a/documents", params={"doc_id": "SOP-7"}, headers=headers).json()
        return v

    # Queued: the version takes the new metadata, the same job stays.
    job = push({"title": "Reinigung", "status": "draft"}).json()["job_id"]
    r = push({"title": "Reinigung", "status": "review"}).json()
    assert r == {"job_id": job, "unchanged": False, "metadata_updated": True, "same_file_as": [],
                 "source_ref_recorded": False}
    assert version()["metadata"]["status"] == "review" and index.updates == []

    # Running: stored, and set on the chunks when the job ends.
    claimed = client.post("/api/v1/internal/jobs/claim", headers=w).json()
    assert claimed["version"]["metadata"]["status"] == "review"
    push({"title": "Reinigung", "status": "released", "related": ["SOP-6"]})
    client.post(f"/api/v1/internal/jobs/{job}/indexed", headers=w, json={"chunks": 4, "related": []})
    assert index.updates[-1][1]["status"] == "released"
    assert version()["related"] == ["SOP-6"]

    # Indexed: set on the chunks at once, without a job; the fields left out are removed.
    r = push({"title": "Reinigung", "status": "obsolete", "document_type": "SOP"})
    assert r.status_code == 200
    assert r.json() == {"job_id": None, "unchanged": True, "metadata_updated": True, "same_file_as": [],
                        "source_ref_recorded": False}
    query, fields = index.updates[-1]
    assert {"term": {"doc_id": "SOP-7"}} in query["bool"]["filter"]
    assert fields == {"title": "Reinigung", "status": "obsolete", "document_type": "SOP", "related": [], "extra": {}}
    v = version()
    assert v["metadata"] == {"title": "Reinigung", "status": "obsolete", "document_type": "SOP"}
    assert v["related"] == []
    # The same file and metadata again: nothing.
    assert push({"title": "Reinigung", "status": "obsolete", "document_type": "SOP"}).json() == \
        {"job_id": None, "unchanged": True, "metadata_updated": False, "same_file_as": [],
         "source_ref_recorded": False}
    assert len(index.updates) == 2
    # A new title names the document in its passages' embeddings: indexed again from the stored
    # file, while the version stays searchable as it is.
    r = push({"title": "Reinigung Mischer KM 200", "status": "obsolete"})
    assert r.status_code == 202 and r.json()["metadata_updated"] is True and r.json()["job_id"]
    job = client.get(f"/api/v1/jobs/{r.json()['job_id']}", headers=headers).json()
    assert job["reason"] == "reindex" and job["state"] == "queued"
    v = version()
    assert v["status"] == "indexed"
    assert v["metadata"]["title"] == "Reinigung Mischer KM 200" and len(index.updates) == 2
    logged = [e["outcome"] for e in client.get("/api/v1/admin/events", params={"kind": "ingest"},
                                                 headers=headers).json()["events"]]
    assert logged.count("metadata_updated") == 1


def test_a_failed_metadata_update_keeps_the_old_metadata(admin, monkeypatch):
    client, headers = admin
    intake.db.run(lambda con: con.execute(
        "INSERT INTO document_version (kb, doc_id, revision, version, filename, content_hash, metadata, status,"
        " pushed_at) VALUES ('a', 'SOP-8', 'A', '1', 'SOP.pdf', ?, '{\"status\": \"draft\"}', 'indexed', 'now')",
        (intake.hashlib.sha256(b"%PDF eight").hexdigest(),)))

    class Failing:
        async def update_by_query(self, index, body, params):
            return {"failures": [{"cause": {"type": "x", "reason": "y"}}]}

    monkeypatch.setattr(clients, "os_client", Failing())
    r = TestClient(api.app, raise_server_exceptions=False).put(
        "/api/v1/kbs/a/documents/SOP-8/revisions/A/versions/1", headers=headers,
        files={"file": ("SOP.pdf", b"%PDF eight", "application/pdf")}, data={"metadata": '{"status": "released"}'})
    assert r.status_code == 500
    [v] = client.get("/api/v1/kbs/a/documents", params={"doc_id": "SOP-8"}, headers=headers).json()
    assert v["metadata"] == {"status": "draft"}


def _version_row(doc_id: str, revision: str, status: str, current: bool, updated_at: str) -> None:
    intake.db.run(lambda con: con.execute(
        "INSERT INTO document_version (kb, doc_id, revision, version, filename, content_hash, metadata, status,"
        " current, pushed_at, updated_at) VALUES ('a', ?, ?, '1', 'x.pdf', 'h', '{}', ?, ?, ?, ?)",
        (doc_id, revision, status, int(current), updated_at, updated_at)))


def test_the_version_list_filters_sorts_and_pages(admin):
    client, headers = admin
    for doc_id, revision, status, current, t in [
        ("D-1", "9", "indexed", False, "2026-12-01T08:00:00.000+00:00"),
        ("D-1", "10", "indexed", True, "2026-12-03T08:00:00.000+00:00"),
        ("D-2", "A", "failed", False, "2026-12-02T08:00:00.000+00:00"),
        ("D-3", "A", "pending", False, "2026-12-04T08:00:00.000+00:00"),
        ("D-4", "A", "deleted", False, "2026-12-05T08:00:00.000+00:00"),
    ]:
        _version_row(doc_id, revision, status, current, t)

    def ids(**params) -> list[str]:
        r = client.get("/api/v1/kbs/a/documents", params=params, headers=headers)
        assert r.status_code == 200, r.text
        return [f"{v['doc_id']}/{v['revision']}" for v in r.json()]

    # Natural order: revision 10 after 9.
    assert ids() == ["D-1/9", "D-1/10", "D-2/A", "D-3/A", "D-4/A"]
    assert ids(status="pending,failed") == ["D-2/A", "D-3/A"]
    assert ids(current="true") == ["D-1/10"]
    # A change feed: changed after a time, oldest change first; a time without a zone is UTC.
    assert ids(since="2026-12-02T08:00:00Z", sort="updated") == ["D-1/10", "D-3/A", "D-4/A"]
    assert ids(since="2026-12-02T09:00:00", sort="updated") == ["D-1/10", "D-3/A", "D-4/A"]
    assert ids(sort="updated") == ["D-1/9", "D-2/A", "D-1/10", "D-3/A", "D-4/A"]

    # Pages: each cursor continues where the page ended, the last page has none.
    for sort in ("doc_id", "updated"):
        seen, cursor = [], None
        while True:
            r = client.get("/api/v1/kbs/a/documents", headers=headers,
                           params={"sort": sort, "limit": 2, **({"cursor": cursor} if cursor else {})})
            seen += [f"{v['doc_id']}/{v['revision']}" for v in r.json()]
            cursor = r.headers.get("X-Next-Cursor")
            if cursor is None:
                break
        assert seen == ids(sort=sort)

    first = client.get("/api/v1/kbs/a/documents", params={"limit": 2}, headers=headers)
    other_sort = {"limit": 2, "sort": "updated", "cursor": first.headers["X-Next-Cursor"]}
    for params in ({"status": "done"}, {"since": "yesterday"}, {"cursor": "not-a-cursor"}, other_sort):
        assert client.get("/api/v1/kbs/a/documents", params=params, headers=headers).status_code == 422


def test_a_queued_job_says_how_many_are_before_it(admin):
    client, headers = admin
    jobs = [client.put(f"/api/v1/kbs/a/documents/Q-{i}/revisions/A/versions/1", headers=headers,
                       files={"file": ("q.pdf", f"%PDF {i}".encode(), "application/pdf")}).json()["job_id"]
            for i in range(3)]
    assert [client.get(f"/api/v1/jobs/{j}", headers=headers).json()["queued_ahead"] for j in jobs] == [0, 1, 2]
    v = client.get("/api/v1/kbs/a/documents", params={"doc_id": "Q-0"}, headers=headers).json()[0]
    assert v["updated_at"] == v["pushed_at"]


def test_mark_indexed_sets_updated_at_to_indexed_at(admin):
    client, headers = admin
    r = client.put("/api/v1/kbs/a/documents/M-1/revisions/A/versions/1", headers=headers,
                   files={"file": ("m.pdf", b"%PDF m", "application/pdf")})
    assert r.status_code == 202
    pushed_at = intake.get_version("a", "M-1", "A", "1")["pushed_at"]
    # Backdate pushed_at/updated_at so the newly indexed timestamp is strictly later.
    earlier = "2026-01-01T00:00:00.000+00:00"
    intake.db.run(lambda con: con.execute(
        "UPDATE document_version SET pushed_at = ?, updated_at = ? WHERE doc_id = 'M-1'", (earlier, earlier)))
    assert pushed_at > earlier

    intake.mark_indexed("a", "M-1", "A", "1", chunks=4, related=[])
    v = intake.get_version("a", "M-1", "A", "1")
    assert v["indexed_at"] is not None
    assert v["updated_at"] == v["indexed_at"]
    listed = client.get("/api/v1/kbs/a/documents", params={"since": earlier, "sort": "updated"}, headers=headers).json()
    assert [row["doc_id"] for row in listed] == ["M-1"]

    # Re-indexing also advances updated_at to the new indexed_at, not the previous indexed_at.
    intake.db.run(lambda con: con.execute(
        "UPDATE document_version SET indexed_at = ?, updated_at = ? WHERE doc_id = 'M-1'", (earlier, earlier)))
    intake.mark_indexed("a", "M-1", "A", "1", chunks=5, related=[])
    v2 = intake.get_version("a", "M-1", "A", "1")
    assert v2["indexed_at"] > earlier and v2["updated_at"] == v2["indexed_at"]



def test_a_new_title_while_indexing_queues_the_version_again(admin, monkeypatch):
    client, headers = admin
    monkeypatch.setenv("WORKER_TOKEN", "worker-secret")
    settings.cache_clear()
    url = "/api/v1/kbs/a/documents/SOP-9/revisions/A/versions/1"

    def push(title: str):
        return client.put(url, files={"file": ("SOP.pdf", b"%PDF nine", "application/pdf")},
                          data={"metadata": json.dumps({"title": title})}, headers=headers).json()

    first = push("Reinigung")["job_id"]
    client.post("/api/v1/internal/jobs/claim", headers={"Authorization": "Bearer worker-secret"})
    # Running: the worker writes the old title; the new one needs a job of its own.
    second = push("Reinigung Mischer")
    assert second["job_id"] not in (None, first) and second["metadata_updated"] is True
    # Queued: the waiting job takes a newer title still, no third job.
    assert push("Reinigung Mischer KM 200")["job_id"] == second["job_id"]


def test_a_dms_link_takes_the_schemes_the_deployment_allows(admin, monkeypatch):
    client, headers = admin
    monkeypatch.setenv("EXTERNAL_URL_SCHEMES", "http, https, kdms, javascript")
    settings.cache_clear()

    def push(url: str) -> int:
        return client.put("/api/v1/kbs/a/documents/L-1/revisions/A/versions/1", headers=headers,
                          files={"file": ("l.pdf", b"%PDF l", "application/pdf")},
                          data={"metadata": json.dumps({"external_url": url})}).status_code

    # A script scheme never, also when listed; nor one the deployment did not list.
    for bad in ("javascript:alert(document.cookie)", "java\tscript:alert(1)", "data:text/html,x", "ftp://x/y",
                "https://a b"):
        assert push(bad) == 422, bad
    assert push("https://dms.corp.example/d/L-1") == 202
    assert push("kdms://doc/L-1") == 202


def test_reindex_queues_stale_and_failed_versions_after_pushes(admin, monkeypatch):
    from lancy import parsing

    client, headers = admin
    current = parsing.profile_id(parsing.profile())
    for doc_id, status, pid in [("R-1", "indexed", current), ("R-2", "indexed", "old-profile"),
                                ("R-3", "invalid", None), ("R-4", "failed", None), ("R-5", "deleted", None)]:
        _version_row(doc_id, "A", status, status == "indexed", "2026-12-01T08:00:00.000+00:00")
        intake.db.run(lambda con, d=doc_id, p=pid: con.execute(
            "UPDATE document_version SET profile_id = ? WHERE doc_id = ?", (p, d)))

    stale = client.get("/api/v1/kbs/a/documents", params={"stale": "true"}, headers=headers).json()
    assert [v["doc_id"] for v in stale] == ["R-2", "R-3"]

    assert client.post("/api/v1/kbs/a/reindex", json={}, headers=headers).json() == {"queued": 3}  # R-2, R-3, R-4
    # Queued already: not twice, and not counted again.
    assert client.post("/api/v1/kbs/a/reindex", json={}, headers=headers).json() == {"queued": 0}
    jobs = intake.db.run(lambda con: con.execute(
        "SELECT doc_id FROM intake_job WHERE reason = 'reindex' AND state = 'queued' ORDER BY doc_id").fetchall())
    assert [j[0] for j in jobs] == ["R-2", "R-3", "R-4"]
    assert client.post("/api/v1/kbs/a/reindex", json={"everything": True}, headers=headers).json() == {"queued": 1}

    # A push queued after them is taken first, and says so.
    push = client.put("/api/v1/kbs/a/documents/P-1/revisions/A/versions/1", headers=headers,
                      files={"file": ("p.pdf", b"%PDF p", "application/pdf")}).json()["job_id"]
    assert client.get(f"/api/v1/jobs/{push}", headers=headers).json()["queued_ahead"] == 0
    first_reindex = client.get("/api/v1/kbs/a/documents", params={"doc_id": "R-1"}, headers=headers).json()
    assert first_reindex[0]["status"] == "indexed"
    claimed = intake.claim_job()
    assert claimed["id"] == push
    # A running re-index is not queued a second time either.
    running = intake.claim_job()
    assert running["reason"] == "reindex"
    assert client.post("/api/v1/kbs/a/reindex", json={"everything": True}, headers=headers).json() == {"queued": 0}
    # Put it back to queued so the deletion check below covers R-2.
    intake.db.run(lambda con: con.execute(
        "UPDATE intake_job SET state = 'queued', started_at = NULL WHERE id = ?", (running["id"],)))

    # Deleting a version cancels its queued re-index.
    async def gone(*args, **kwargs):
        return {"deleted": 0}

    class Index:
        delete_by_query = staticmethod(gone)

    monkeypatch.setattr(clients, "os_client", Index())

    async def refresh(os_client, kb, doc_id):
        return None

    monkeypatch.setattr(intake, "refresh", refresh)
    client.delete("/api/v1/kbs/a/documents/R-2", headers=headers)
    states = dict(intake.db.run(lambda con: con.execute(
        "SELECT doc_id, state FROM intake_job WHERE reason = 'reindex'").fetchall()))
    assert states["R-2"] == "cancelled" and states["R-3"] == "queued"
    logged = [e["outcome"] for e in client.get("/api/v1/admin/events", params={"kind": "ingest"},
                                                 headers=headers).json()["events"]]
    assert logged.count("reindex_queued") == 4


def test_a_retitled_push_preserves_delete_previous(admin):
    client, headers = admin
    url = "/api/v1/kbs/a/documents/RET-1/revisions/B/versions/1"
    r = client.put(url, headers=headers, files={"file": ("r.pdf", b"%PDF r", "application/pdf")},
                   data={"metadata": json.dumps({"title": "Alt"})})
    assert r.status_code == 202
    intake.mark_indexed("a", "RET-1", "B", "1", chunks=2, related=[])
    intake.finish_job(r.json()["job_id"], "done")

    # Retitling with delete_previous=true keeps the flag on the queued re-index job.
    r2 = client.put(url, headers=headers, files={"file": ("r.pdf", b"%PDF r", "application/pdf")},
                    data={"metadata": json.dumps({"title": "Neu"}), "delete_previous": "true"})
    assert r2.status_code == 202
    job = intake.get_job(r2.json()["job_id"])
    assert job["reason"] == "reindex" and job["delete_previous"] is True


class _CountingIndex:
    """A failed re-index's chunks: how many it wrote, and what is deleted."""

    def __init__(self, written: int):
        self.written, self.deleted = written, []

    async def count(self, index, body, params):
        return {"count": self.written}

    async def delete_by_query(self, index, body, params):
        self.deleted.append(body["query"])
        return {"deleted": 1}


def test_a_failed_reindex_never_leaves_two_chunk_sets(admin, monkeypatch):
    async def refresh(os_client, kb, doc_id):
        return None

    monkeypatch.setattr(intake, "refresh", refresh)
    for written, status, deleted in ((0, "indexed", 0), (3, "failed", 1)):
        _version_row(f"F-{written}", "A", "indexed", True, "2026-12-01T08:00:00.000+00:00")
        job = {"id": f"j{written}", "kb": "a", "doc_id": f"F-{written}", "revision": "A", "version": "1",
               "reason": "reindex"}
        index = _CountingIndex(written)
        asyncio.run(intake.fail_job(index, job, "embedder down", cancelled=False))
        [v] = intake.list_versions("a", f"F-{written}")
        # Nothing written: the version keeps its chunks and status. Written: none of its chunks stay.
        assert (v["status"], len(index.deleted)) == (status, deleted)
        assert "embedder down" in v["error"]


def test_the_same_file_under_another_document_id_is_indexed_and_reported(admin, monkeypatch):
    client, headers = admin

    def push(doc_id: str):
        return client.put(f"/api/v1/kbs/a/documents/{doc_id}/revisions/A/versions/1", headers=headers,
                          files={"file": ("cert.pdf", b"%PDF certificate", "application/pdf")}).json()

    assert push("CERT-1")["same_file_as"] == []
    second = push("CERT-2")
    # Indexed anyway (its own job), and named.
    assert second["job_id"] and second["same_file_as"] == ["CERT-1/A/1"]
    listed = {v["doc_id"]: v["same_file_as"] for v in client.get("/api/v1/kbs/a/documents", headers=headers).json()}
    assert listed == {"CERT-1": ["CERT-2/A/1"], "CERT-2": ["CERT-1/A/1"]}
    [event] = [e for e in client.get("/api/v1/admin/events", params={"kind": "ingest"}, headers=headers).json()["events"]
               if e["outcome"] == "duplicate_file"]
    assert event["subject"] == "CERT-2/A/1" and event["detail"]["same_file_as"] == ["CERT-1/A/1"]

    async def gone(*args, **kwargs):
        return {"deleted": 0}

    async def refresh(os_client, kb, doc_id):
        return None

    class Index:
        delete_by_query = staticmethod(gone)

    monkeypatch.setattr(clients, "os_client", Index())
    monkeypatch.setattr(intake, "refresh", refresh)
    client.delete("/api/v1/kbs/a/documents/CERT-1", headers=headers)
    listed = {v["doc_id"]: v["same_file_as"] for v in client.get("/api/v1/kbs/a/documents", headers=headers).json()}
    assert listed == {"CERT-1": [], "CERT-2": []}


def test_index_file_preserves_write_error_when_rollback_fails(tmp_path, monkeypatch):
    from haystack import Document

    from lancy import ingest, parsing, quality

    doc_path = tmp_path / "note.md"
    doc_path.write_text("# Note\n\nBody.\n")
    fake_chunk = Document(id="c1", content="Body.", meta={"kb": "a", "doc": "note.md"})

    monkeypatch.setattr(parsing, "parse", lambda p, content_hash=None: object())
    monkeypatch.setattr(parsing, "clean", lambda parsed: {})
    monkeypatch.setattr(parsing, "chunk", lambda parsed, kb, doc, meta: [fake_chunk])
    monkeypatch.setattr(quality, "check", lambda parsed, chunks, chars, max_tokens: {})

    class Embedder:
        async def run_async(self, documents):
            return {"documents": documents}

    class FailingStore:
        async def write_documents_async(self, documents, policy):
            raise RuntimeError("write timed out")

    async def chunk_ids(*args, **kwargs):
        return set()

    async def failing_delete(*args, **kwargs):
        raise ConnectionError("opensearch down")

    monkeypatch.setattr(search, "chunk_ids", chunk_ids)
    monkeypatch.setattr(search, "delete_ids", failing_delete)

    with pytest.raises(RuntimeError, match="write timed out"):
        asyncio.run(ingest.index_file(doc_path, "a", "note.md", FailingStore(), Embedder(), object()))


def test_the_queue_view_shows_the_worker_the_jobs_in_order_and_the_last_day(admin, monkeypatch):
    client, headers = admin
    monkeypatch.setenv("WORKER_TOKEN", "worker-secret")
    settings.cache_clear()
    monkeypatch.setattr(intake, "_worker_contact", None)
    w = {"Authorization": "Bearer worker-secret"}
    push = lambda doc, title: client.put(  # noqa: E731
        f"/api/v1/kbs/a/documents/{doc}/revisions/A/versions/1", headers=headers,
        data={"metadata": json.dumps({"title": title})},
        files={"file": (f"{doc}.pdf", f"%PDF {doc}".encode(), "application/pdf")}).json()["job_id"]
    first, second = push("J-1", "Erste"), push("J-2", "Zweite")
    reindex = push("J-3", "Dritte")
    intake.db.run(lambda con: con.execute("UPDATE intake_job SET reason = 'reindex' WHERE id = ?", (reindex,)))
    later = push("J-4", "Vierte")

    q = client.get("/api/v1/admin/jobs", headers=headers).json()
    assert q["worker_contact"] is None and q["running"] == [] and q["finished"] == []
    assert q["queued"] == {"total": 4, "pushes": 3, "reindexes": 1}
    # The worker's order: pushes first, then re-indexes.
    assert [j["id"] for j in q["next"]] == [first, second, later, reindex]
    assert (q["next"][0]["title"], q["next"][0]["filename"]) == ("Erste", "J-1.pdf")

    assert client.post("/api/v1/internal/jobs/claim", headers=w).json()["job"]["id"] == first
    client.post(f"/api/v1/internal/jobs/{first}/step", headers=w, json={"step": "indexing"})
    client.post(f"/api/v1/jobs/{second}/cancel", headers=headers)
    q = client.get("/api/v1/admin/jobs", headers=headers).json()
    assert q["worker_contact"] is not None and q["worker_contact"] <= q["now"]
    assert [(j["id"], j["step"]) for j in q["running"]] == [(first, "indexing")]
    assert [j["id"] for j in q["finished"]] == [second] and q["finished"][0]["state"] == "cancelled"
    assert q["last_day"] == {"done": 0, "failed": 0, "cancelled": 1, "done_last_hour": 0,
                             "median_run_seconds": None, "median_wait_seconds": None}

    intake.finish_job(first, "done")
    q = client.get("/api/v1/admin/jobs", params={"finished": "done", "limit": 1}, headers=headers).json()
    assert [j["id"] for j in q["finished"]] == [first] and len(q["next"]) == 1
    assert q["last_day"]["done"] == q["last_day"]["done_last_hour"] == 1
    assert q["last_day"]["median_run_seconds"] >= 0 and q["last_day"]["median_wait_seconds"] >= 0
    assert client.get("/api/v1/admin/jobs", params={"finished": "queued"}, headers=headers).status_code == 422
