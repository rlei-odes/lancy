"""Files in and out, offline: which pushed file types the intake accepts, and
how the citation viewer serves an original (only a PDF inline)."""

import pytest
from fastapi.testclient import TestClient

from lancy import api, auth, clients, search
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
