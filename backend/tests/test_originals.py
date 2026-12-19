"""Document sources and the originals cache (lancy.originals,
docs/adr/0003-originals-from-the-dms.md): the request template, the checks on
the source file, fetching with the hash check, and the cache's limits. No
database and no network: the DMS is an httpx.MockTransport."""

import hashlib
import json
import os
import time

import httpx
import pytest

from lancy import originals
from lancy.config import settings

PDF = b"%PDF-1.7 the indexed file"
SHA = hashlib.sha256(PDF).hexdigest()
PROFILE = """
sources:
  profile:
    title: PRO.FILE
    request:
      method: POST
      url: "{base}/Procad/Profile/AppServer/rest/{tenant}/secure/IMobilityService/DownloadFileAttachment"
      headers: {X-AppId: de.companyname.app1, Accept-Language: de}
      json: [{key: "{source_ref}"}]
    values: {base: "http://procadtest", tenant: profiletest}
    auth: {basic: {username_env: DMS_USERNAME, password_env: DMS_PASSWORD}}
    source_ref_pattern: "urn:key:Document:[0-9]+"
    allow_http: true
"""
RECORD = {"content_hash": SHA, "source_ref": "urn:key:Document:98631", "doc_id": "000015680", "revision": "B",
          "version": "002", "filename": "Spec 12.pdf"}


@pytest.fixture
def sources_file(monkeypatch, tmp_path):
    """Write a DOCUMENT_SOURCES file and point the settings at it, with the
    cache in tmp_path; returns a function taking the YAML."""
    monkeypatch.setenv("ORIGINALS_CACHE_DIR", str(tmp_path / "originals"))
    monkeypatch.setenv("DMS_USERNAME", "svc.lancy")
    monkeypatch.setenv("DMS_PASSWORD", "s3cret-pw")

    def use(text: str):
        path = tmp_path / "sources.yaml"
        path.write_text(text, encoding="utf-8")
        monkeypatch.setenv("DOCUMENT_SOURCES", str(path))
        settings.cache_clear()
        originals.sources.cache_clear()
        return originals.sources()

    yield use
    settings.cache_clear()
    originals.sources.cache_clear()


@pytest.fixture
def dms(monkeypatch):
    """The DMS: answers each request with the next of `answers` (a status and
    a body, or an exception), and records the requests."""
    state = {"answers": [], "requests": []}

    def handler(request: httpx.Request) -> httpx.Response:
        state["requests"].append(request)
        answer = state["answers"].pop(0)
        if isinstance(answer, Exception):
            raise answer
        status, body = answer
        return httpx.Response(status, content=body, headers={"Content-Type": "application/octet-stream"})

    monkeypatch.setattr(originals, "_transport", httpx.MockTransport(handler))
    return state


def test_the_request_is_built_from_the_template_with_the_record_as_data(sources_file):
    source = sources_file(PROFILE)["profile"]
    request = source.request({**RECORD, "source_ref": 'urn:key:Document:1"}, {"x'})
    assert request["method"] == "POST"
    assert request["url"] == ("http://procadtest/Procad/Profile/AppServer/rest/profiletest/secure/IMobilityService/"
                              "DownloadFileAttachment")
    # The reference is a value in the body, never text spliced into it.
    assert request["json"] == [{"key": 'urn:key:Document:1"}, {"x'}]
    assert request["headers"]["X-AppId"] == "de.companyname.app1"
    assert request["headers"]["Authorization"] == "Basic c3ZjLmxhbmN5OnMzY3JldC1wdw=="


def test_a_record_value_in_the_url_is_one_encoded_path_segment(sources_file):
    source = sources_file("""
sources:
  rest:
    request: {url: "https://dms.example.com/api/files/{source_ref|url}/content", params: {v: "{version}"}}
    auth: {bearer: {token_env: DMS_PASSWORD}}
""")["rest"]
    request = source.request({**RECORD, "source_ref": "../admin?x=1"})
    assert request["url"] == "https://dms.example.com/api/files/..%2Fadmin%3Fx%3D1/content"
    assert request["params"] == {"v": "002"}
    assert request["headers"]["Authorization"] == "Bearer s3cret-pw"


@pytest.mark.parametrize("text, error", [
    ('url: "https://dms/{source_ref}"', "write {source_ref|url}"),
    ('url: "https://dms/{nope|url}"', "unknown placeholder"),
    ('url: "https://dms/x", headers: {X-Ref: "{source_ref}"}', "unknown placeholder"),
    ('url: "ftp://dms/x"', "http:// or https://"),
    ('url: "http://dms/x"', "need `allow_http: true`"),
    ('url: "https://dms/x", method: DELETE', "GET or POST"),
])
def test_a_source_file_that_cannot_be_used_stops_the_start(sources_file, text, error):
    with pytest.raises(originals.SourceConfigError, match=error.replace("{", r"\{").replace("|", r"\|")):
        sources_file(f"""
sources:
  bad:
    request: {{{text}}}
    auth: {{basic: {{username_env: DMS_USERNAME, password_env: DMS_PASSWORD}}}}
""")


def test_a_credential_missing_from_the_environment_stops_the_start(sources_file, monkeypatch):
    monkeypatch.delenv("DMS_PASSWORD")
    with pytest.raises(originals.SourceConfigError, match="DMS_PASSWORD is not set"):
        sources_file(PROFILE)


def test_a_reference_must_be_one_the_source_can_have_given(sources_file):
    source = sources_file(PROFILE)["profile"]
    source.check_ref("urn:key:Document:98631")
    for bad in ("98631", "urn:key:Document:1\n", "", "urn:key:Document:" + "1" * 2000):
        with pytest.raises(ValueError):
            source.check_ref(bad)


def test_a_fetched_original_is_checked_and_cached(sources_file, dms):
    sources_file(PROFILE)
    dms["answers"] = [(200, PDF)]
    path = originals.fetch("profile", RECORD)
    assert path.read_bytes() == PDF
    assert path.name == f"{SHA}.pdf"  # the suffix Docling reads the format from
    assert json.loads(dms["requests"][0].content) == [{"key": "urn:key:Document:98631"}]
    # The second time from the cache: the DMS is not asked.
    assert originals.fetch("profile", RECORD) == path
    assert len(dms["requests"]) == 1


def test_a_file_that_is_not_the_one_indexed_is_never_kept(sources_file, dms):
    sources_file(PROFILE)
    dms["answers"] = [(200, b"%PDF re-rendered")]
    with pytest.raises(originals.OriginalUnavailable) as caught:
        originals.fetch("profile", RECORD)
    assert caught.value.kind == "changed"
    assert originals.cached(SHA, "x.pdf") is None
    assert not any((settings().originals_cache_dir / ".incoming").iterdir())


def test_a_refused_login_is_not_retried_and_the_password_never_shown(sources_file, dms):
    sources_file(PROFILE)
    dms["answers"] = [(401, b'[{"Message": "User unauthorized s3cret-pw"}]')]
    with pytest.raises(originals.OriginalUnavailable) as caught:
        originals.fetch("profile", RECORD)
    assert caught.value.kind == "refused"
    assert "s3cret-pw" not in str(caught.value)
    assert len(dms["requests"]) == 1


def test_a_gateway_error_or_a_network_failure_is_retried_once(sources_file, dms):
    sources_file(PROFILE)
    dms["answers"] = [(503, b""), (200, PDF)]
    assert originals.fetch("profile", RECORD).read_bytes() == PDF
    originals.clear()
    dms["answers"] = [httpx.ConnectError("down"), httpx.ConnectError("down")]
    with pytest.raises(originals.OriginalUnavailable) as caught:
        originals.fetch("profile", RECORD)
    assert caught.value.kind == "unreachable"
    assert len(dms["requests"]) == 4


def test_a_redirect_is_not_followed(sources_file, dms):
    sources_file(PROFILE)
    dms["answers"] = [(302, b"")]
    with pytest.raises(originals.OriginalUnavailable):
        originals.fetch("profile", RECORD)
    assert len(dms["requests"]) == 1


def test_without_a_source_or_a_reference_nothing_is_fetched(sources_file, dms):
    sources_file(PROFILE)
    for source, record in ((None, RECORD), ("other", RECORD), ("profile", {**RECORD, "source_ref": None})):
        with pytest.raises(originals.OriginalUnavailable) as caught:
            originals.fetch(source, record)
        assert caught.value.kind == "no_source"
    assert dms["requests"] == []


def test_the_cache_drops_what_was_not_used_for_its_days_then_the_least_recently_used(sources_file, monkeypatch, tmp_path):
    sources_file(PROFILE)
    now = time.time()
    files = {}
    for i, age_days in enumerate((400, 10, 5, 1)):
        src = tmp_path / f"f{i}.pdf"
        src.write_bytes(bytes([i]) * 1000)
        h = hashlib.sha256(src.read_bytes()).hexdigest()
        files[age_days] = originals.keep(src, h, "f.pdf")
        os.utime(files[age_days], (now - age_days * 86400, now - age_days * 86400))
    monkeypatch.setenv("ORIGINALS_CACHE_MAX_GB", str(2500 / 2**30))  # room for two files
    settings.cache_clear()
    assert originals.prune(now) == {"files": 2, "bytes": 2000}
    assert not files[400].exists() and not files[10].exists()
    assert files[5].exists() and files[1].exists()
    summary = originals.summary({"kb": {files[5].name[:64], "0" * 64}})
    assert summary["files"] == 2 and summary["kbs"]["kb"] == {"files": 1, "bytes": 1000}


def test_reading_a_cached_file_counts_as_use(sources_file, tmp_path):
    sources_file(PROFILE)
    src = tmp_path / "a.pdf"
    src.write_bytes(PDF)
    kept = originals.keep(src, SHA, "a.pdf")
    os.utime(kept, (0, 0))
    assert originals.cached(SHA, "other name.pdf") == kept
    assert kept.stat().st_mtime > time.time() - 60
