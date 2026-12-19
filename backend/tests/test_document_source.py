"""A KB with a document source (docs/adr/0003-originals-from-the-dms.md),
offline: pushes carry the DMS's reference, the pushed file moves into the
originals cache once indexed, and the citation viewer and the ingest worker
fetch the original from the DMS (an httpx.MockTransport) when it is not
there, serving it only when it is the file that was indexed."""

import hashlib
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from lancy import api, auth, clients, intake, originals, parsing, search, worker
from lancy.config import settings

PASSWORD = "correct horse battery"
PDF = b"%PDF-1.7 the released file"
SHA = hashlib.sha256(PDF).hexdigest()
URL = "/api/v1/kbs/dms/documents/000015680/revisions/B/versions/002"
DOC = "000015680/B/002/Spec.pdf"
W = {"Authorization": "Bearer worker-secret"}
SOURCES = """
sources:
  profile:
    title: PRO.FILE
    request:
      method: POST
      url: "{base}/IMobilityService/DownloadFileAttachment"
      json: [{key: "{source_ref}"}]
    values: {base: "https://procad.example"}
    auth: {basic: {username_env: DMS_USERNAME, password_env: DMS_PASSWORD}}
    source_ref_pattern: "urn:key:Document:[0-9]+"
"""


@pytest.fixture
def kb(app_db, monkeypatch, tmp_path):
    """An admin who reads KB `dms`, which fetches its originals from the
    source `profile`; the DMS answers with `dms["answers"]` in turn."""
    monkeypatch.setenv("INTAKE_DIR", str(tmp_path / "intake"))
    monkeypatch.setenv("ORIGINALS_CACHE_DIR", str(tmp_path / "originals"))
    monkeypatch.setenv("PARSE_CACHE_DIR", str(tmp_path / "parsed"))
    monkeypatch.setenv("WORKER_TOKEN", "worker-secret")
    monkeypatch.setenv("DMS_USERNAME", "svc.lancy")
    monkeypatch.setenv("DMS_PASSWORD", "s3cret-pw")
    (tmp_path / "sources.yaml").write_text(SOURCES, encoding="utf-8")
    monkeypatch.setenv("DOCUMENT_SOURCES", str(tmp_path / "sources.yaml"))
    settings.cache_clear()
    originals.sources.cache_clear()

    dms = {"answers": [], "requests": []}

    def handler(request: httpx.Request) -> httpx.Response:
        dms["requests"].append(json.loads(request.content))
        status, body = dms["answers"].pop(0)
        return httpx.Response(status, content=body)

    monkeypatch.setattr(originals, "_transport", httpx.MockTransport(handler))

    async def has_document(os_client, index, kb, doc):
        return True

    async def refresh(os_client, kb, doc_id):
        return None

    monkeypatch.setattr(search, "has_document", has_document)
    monkeypatch.setattr(intake, "refresh", refresh)
    monkeypatch.setattr(clients, "os_client", None)
    client = TestClient(api.app)
    auth.create_local_user("admin", PASSWORD, "Admin", ["qm"], is_admin=True)
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": PASSWORD})
    client.cookies.clear()
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    client.put("/api/v1/admin/kbs/dms", json={"title": "DMS"}, headers=headers)
    client.put("/api/v1/admin/kbs/dms/groups", json={"groups": ["qm"]}, headers=headers)
    r = client.put("/api/v1/admin/kbs/dms/document-source", json={"source": "profile"}, headers=headers)
    assert r.status_code == 200, r.text
    yield client, headers, dms, tmp_path
    originals.sources.cache_clear()
    settings.cache_clear()


def _push(client, headers, ref: str | None = "urn:key:Document:98631", body: bytes = PDF):
    data = {"source_ref": ref} if ref is not None else {}
    return client.put(URL, files={"file": ("Spec.pdf", body, "application/pdf")}, data=data, headers=headers)


def _index(client, job_id: str) -> None:
    assert client.post("/api/v1/internal/jobs/claim", headers=W).json()["job"]["id"] == job_id
    assert client.post(f"/api/v1/internal/jobs/{job_id}/indexed", headers=W,
                       json={"chunks": 3, "related": []}).status_code == 200


def test_a_reference_must_be_one_the_source_can_have_given(kb):
    client, headers, _, _ = kb
    assert _push(client, headers, "98631").status_code == 422
    r = _push(client, headers)
    assert r.status_code == 202, r.text
    [v] = client.get("/api/v1/kbs/dms/documents", headers=headers).json()
    assert v["source_ref"] == "urn:key:Document:98631"


def test_a_file_from_outside_the_dms_keeps_its_file(kb):
    client, headers, dms, _ = kb
    # Intranet Markdown in the same KB: no DMS number, no reference.
    url = "/api/v1/kbs/dms/documents/intranet-onboarding/revisions/A/versions/1"
    r = client.put(url, files={"file": ("Onboarding.md", b"# Onboarding\n\nFirst day.", "text/markdown")},
                   headers=headers)
    assert r.status_code == 202, r.text
    _index(client, r.json()["job_id"])
    kept = intake.file_path("dms", "intranet-onboarding", "A", "1", "Onboarding.md")
    assert kept.exists()
    saved = client.get("/api/v1/kbs/dms/file", params={"doc": "intranet-onboarding/A/1/Onboarding.md"},
                       headers=headers)
    assert saved.status_code == 200 and saved.headers["content-disposition"].startswith("attachment")
    assert dms["requests"] == []


def test_an_indexed_versions_file_moves_into_the_cache_and_is_served_from_there(kb):
    client, headers, dms, tmp_path = kb
    _index(client, _push(client, headers).json()["job_id"])
    assert not intake.file_path("dms", "000015680", "B", "002", "Spec.pdf").exists()
    assert originals.cached(SHA, "Spec.pdf").read_bytes() == PDF
    r = client.get("/api/v1/kbs/dms/file", params={"doc": DOC}, headers=headers)
    assert r.status_code == 200 and r.content == PDF
    assert r.headers["content-disposition"].startswith("inline")
    assert dms["requests"] == []


def test_an_original_gone_from_the_cache_is_fetched_by_its_reference(kb):
    client, headers, dms, _ = kb
    _index(client, _push(client, headers).json()["job_id"])
    originals.clear()
    dms["answers"] = [(200, PDF)]
    r = client.get("/api/v1/kbs/dms/file", params={"doc": DOC}, headers=headers)
    assert r.status_code == 200 and r.content == PDF
    assert dms["requests"] == [[{"key": "urn:key:Document:98631"}]]


def test_a_file_changed_in_the_dms_is_not_served_and_is_logged(kb):
    client, headers, dms, _ = kb
    _index(client, _push(client, headers).json()["job_id"])
    originals.clear()
    dms["answers"] = [(200, b"%PDF-1.7 rendered again")]
    r = client.get("/api/v1/kbs/dms/file", params={"doc": DOC}, headers=headers)
    assert r.status_code == 409
    [event] = client.get("/api/v1/admin/events", params={"kind": "original"}, headers=headers).json()["events"]
    assert (event["outcome"], event["kb"], event["subject"]) == ("changed", "dms", DOC)


def test_the_same_file_with_a_reference_records_it_and_releases_the_kept_file(kb):
    client, headers, _, _ = kb
    # Pushed before the KB had a source: no reference, the file kept.
    client.put("/api/v1/admin/kbs/dms/document-source", json={"source": None}, headers=headers)
    _index(client, _push(client, headers, None).json()["job_id"])
    assert intake.file_path("dms", "000015680", "B", "002", "Spec.pdf").exists()
    client.put("/api/v1/admin/kbs/dms/document-source", json={"source": "profile"}, headers=headers)
    # The sync pushes it again with its reference: recorded, nothing indexed again.
    r = _push(client, headers)
    assert r.status_code == 200 and r.json()["source_ref_recorded"] is True and r.json()["job_id"] is None
    assert not intake.file_path("dms", "000015680", "B", "002", "Spec.pdf").exists()
    assert originals.cached(SHA, "Spec.pdf") is not None


def test_a_reindex_fetches_the_original_only_when_the_parse_cache_misses(kb, monkeypatch):
    client, headers, dms, tmp_path = kb
    _index(client, _push(client, headers).json()["job_id"])
    originals.clear()
    version = client.get("/api/v1/kbs/dms/documents", headers=headers).json()[0]
    job = {"kb": "dms", "doc_id": "000015680", "revision": "B", "version": "002"}
    stored = intake.file_path("dms", "000015680", "B", "002", "Spec.pdf")

    monkeypatch.setattr(parsing, "is_cached", lambda path, content_hash: True)
    assert worker._source_file(job, version, "profile") == stored  # read from the parse cache by the hash
    assert dms["requests"] == []

    monkeypatch.setattr(parsing, "is_cached", lambda path, content_hash: False)
    dms["answers"] = [(200, PDF)]
    fetched = worker._source_file(job, version, "profile")
    assert fetched.read_bytes() == PDF and fetched.suffix == ".pdf"


def test_the_administration_shows_the_sources_and_the_cache(kb):
    client, headers, _, _ = kb
    _index(client, _push(client, headers).json()["job_id"])
    r = client.get("/api/v1/admin/originals", headers=headers).json()
    assert r["sources"] == [{"name": "profile", "title": "PRO.FILE", "host": "procad.example", "auth": "basic",
                             "kbs": ["dms"]}]
    assert r["cache"]["files"] == 1 and r["cache"]["kbs"]["dms"] == {"files": 1, "bytes": len(PDF)}
    assert "s3cret-pw" not in json.dumps(r)
    assert client.put("/api/v1/admin/kbs/dms/document-source", json={"source": "nope"},
                      headers=headers).status_code == 422
    assert client.delete("/api/v1/admin/originals/cache", headers=headers).json() == {"files": 1, "bytes": len(PDF)}
    assert client.get("/api/v1/admin/originals", headers=headers).json()["cache"]["files"] == 0
