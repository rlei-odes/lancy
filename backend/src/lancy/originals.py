"""Originals from a document source: a KB's files fetched from the DMS when
they are needed, instead of kept (docs/adr/0003-originals-from-the-dms.md).

A KB either keeps every pushed file (the default) or names a document
source, one of those in the `DOCUMENT_SOURCES` file. A push to such a KB
carries `source_ref`, the DMS's own identifier of exactly that file; once the
version is indexed, its pushed file moves into the originals cache, and when
it is needed again and no longer there, it is fetched from the source by its
reference with one templated request.

The cache holds files by their SHA-256, the hash stored with each version at
its push. A fetched file whose hash differs is never kept or served: the
stored page boxes would mark the wrong places on another file. Keyed by
content, a cached file cannot go stale, so it stays until it has been unused
for `ORIGINALS_CACHE_DAYS`, or until the cache is over its size and it is
among the least recently used. Use is the file's modification time, touched
on every read, so the ingest worker (which never opens the app database) and
the API share the cache without bookkeeping.

The source file, YAML:

    sources:
      profile:
        title: PRO.FILE
        request:
          method: POST
          url: "{base}/Procad/Profile/AppServer/rest/{tenant}/secure/...IMobilityService/DownloadFileAttachment"
          headers: {X-AppId: de.companyname.app1}
          json: [{key: "{source_ref}"}]
        values: {base: "http://PROCADAPP", tenant: profile}
        auth: {basic: {username_env: DMS_USERNAME, password_env: DMS_PASSWORD}}
        source_ref_pattern: "urn:key:Document:[0-9]+"
        allow_http: true

Placeholders: `{source_ref}`, `{doc_id}`, `{revision}`, `{version}`,
`{filename}` from Lancy's record of the version, and the source's own
`values`. In the URL a record's value must be written `{name|url}` and is
percent-encoded as one path segment; in `params` (the query string) and in a
`json` body it is data, encoded by the request, never spliced into text.
Headers take the source's `values` only. Nothing from a reader's request
reaches a template: the reference comes from Lancy's own record.

Auth: none, `basic` (`username_env`, `password_env`), `bearer` (`token_env`)
or `header` (`name`, `value_env`); secrets come from the environment only,
and never appear in an error. Plain `http://` with credentials is refused
unless the source sets `allow_http: true`. A redirect is not followed; a 401
or 403 is not retried (a wrong password must not lock the DMS account); a
502, 503, 504 or a network error is retried once.
"""

import argparse
import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
import yaml

from lancy.config import settings

logger = logging.getLogger("lancy.originals")

_BLOCK = 1 << 20
_SHA256 = re.compile(r"[0-9a-f]{64}")
_SUFFIX = re.compile(r"\.[a-z0-9]{1,10}")
_CACHED = re.compile(r"([0-9a-f]{64})(\.[a-z0-9]{1,10})?")
_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")
_PLACEHOLDER = re.compile(r"\{([a-z_]+)(\|url)?\}")
# Lancy's record of a version, as a template can name it.
RECORD_FIELDS = ("source_ref", "doc_id", "revision", "version", "filename")
SOURCE_REF_MAX = 2000
_METHODS = {"GET", "POST"}
_PRUNE_SECONDS = 3600
# Tests replace the network (httpx.MockTransport).
_transport: httpx.BaseTransport | None = None


class SourceConfigError(ValueError):
    """The document source file cannot be used; stops the start."""


class OriginalUnavailable(Exception):
    """The original cannot be had now. `kind`: no_source (the KB's source is
    not configured, or the version has no reference), unreachable (network,
    timeout, 5xx), refused (401, 403), not_found (another 4xx), too_large,
    changed (the DMS's file is not the one indexed)."""

    def __init__(self, kind: str, message: str, retry: bool = False):
        super().__init__(message)
        self.kind = kind
        self.retry = retry  # a 502, 503, 504 or a network error: worth one more try


@dataclass(frozen=True)
class Source:
    name: str
    title: str
    method: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    params: dict[str, str] = field(default_factory=dict)
    json: Any = None
    values: dict[str, str] = field(default_factory=dict)
    auth: dict = field(default_factory=dict)
    source_ref_pattern: str | None = None
    allow_http: bool = False
    ca_bundle: str | None = None
    timeout_s: float = 10
    read_timeout_s: float = 30

    # ── Templates ────────────────────────────────────────────────────────

    def _fill(self, text: str, record: dict, where: str) -> str:
        def one(m: re.Match) -> str:
            name, url = m.group(1), m.group(2) is not None
            if name in self.values and not url:
                return self.values[name]
            if name in RECORD_FIELDS and where != "headers":
                if where == "url" and not url:
                    raise SourceConfigError(f"source {self.name}: write {{{name}|url}} in the URL")
                value = str(record.get(name) or "")
                return quote(value, safe="") if url else value
            raise SourceConfigError(f"source {self.name}: unknown placeholder {m.group(0)} in {where}")
        return _PLACEHOLDER.sub(one, text)

    def _data(self, value: Any, record: dict) -> Any:
        if isinstance(value, str):
            return self._fill(value, record, "body")
        if isinstance(value, list):
            return [self._data(v, record) for v in value]
        if isinstance(value, dict):
            return {k: self._data(v, record) for k, v in value.items()}
        return value

    def request(self, record: dict) -> dict:
        """httpx.request's arguments for one version's file."""
        args: dict[str, Any] = {
            "method": self.method,
            "url": self._fill(self.url, record, "url"),
            "headers": {k: self._fill(v, record, "headers") for k, v in self.headers.items()} | self._auth_header(),
        }
        if self.params:
            args["params"] = {k: self._fill(v, record, "params") for k, v in self.params.items()}
        if self.json is not None:
            args["json"] = self._data(self.json, record)
        return args

    def _secret(self, key: str) -> str:
        return os.environ.get(self.auth[next(iter(self.auth))][key], "")

    def _auth_header(self) -> dict[str, str]:
        kind = next(iter(self.auth), None)
        if kind == "basic":
            pair = f"{self._secret('username_env')}:{self._secret('password_env')}".encode()
            return {"Authorization": f"Basic {base64.b64encode(pair).decode()}"}
        if kind == "bearer":
            return {"Authorization": f"Bearer {self._secret('token_env')}"}
        if kind == "header":
            return {self.auth["header"]["name"]: self._secret("value_env")}
        return {}

    def secrets(self) -> list[str]:
        """The credential values, kept out of error messages."""
        kind = next(iter(self.auth), None)
        if kind is None:
            return []
        return [os.environ.get(v, "") for k, v in self.auth[kind].items() if k.endswith("_env")]

    def check_ref(self, ref: str) -> None:
        """Refuse a reference this source cannot have given."""
        check_ref(ref)
        if self.source_ref_pattern and not re.fullmatch(self.source_ref_pattern, ref):
            raise ValueError(f"source_ref: not a reference of the document source {self.name}")


def check_ref(ref: str) -> None:
    """Refuse a reference that is empty, too long or has a control character
    (any source's; a KB without one may record references ahead of one)."""
    if not ref or len(ref) > SOURCE_REF_MAX or any(ord(c) < 32 or ord(c) == 127 for c in ref):
        raise ValueError("source_ref: empty, longer than 2000 characters or with a control character")


def _source(name: str, raw: Any) -> Source:
    if not _NAME.fullmatch(name):
        raise SourceConfigError(f"source name {name!r}: lower-case letters, digits, - and _")
    if not isinstance(raw, dict) or not isinstance(raw.get("request"), dict):
        raise SourceConfigError(f"source {name}: a mapping with `request`")
    req = raw["request"]
    if unknown := set(raw) - {"title", "request", "values", "auth", "source_ref_pattern", "allow_http", "ca_bundle",
                              "timeout_s", "read_timeout_s"}:
        raise SourceConfigError(f"source {name}: unknown keys {', '.join(sorted(unknown))}")
    if unknown := set(req) - {"method", "url", "headers", "params", "json"}:
        raise SourceConfigError(f"source {name}: unknown request keys {', '.join(sorted(unknown))}")
    method = str(req.get("method", "GET")).upper()
    if method not in _METHODS:
        raise SourceConfigError(f"source {name}: method GET or POST")
    auth = raw.get("auth") or {}
    if not isinstance(auth, dict) or len(auth) > 1:
        raise SourceConfigError(f"source {name}: auth is one of basic, bearer, header")
    needed = {"basic": {"username_env", "password_env"}, "bearer": {"token_env"}, "header": {"name", "value_env"}}
    for kind, spec in auth.items():
        if kind not in needed or not isinstance(spec, dict) or set(spec) != needed[kind]:
            raise SourceConfigError(f"source {name}: auth {kind} needs {', '.join(sorted(needed.get(kind, ())))}")
        for key, env in spec.items():
            if key.endswith("_env") and not os.environ.get(env):
                raise SourceConfigError(f"source {name}: the environment variable {env} is not set")
    values = {str(k): str(v) for k, v in (raw.get("values") or {}).items()}
    if clash := set(values) & set(RECORD_FIELDS):
        raise SourceConfigError(f"source {name}: values may not be named {', '.join(sorted(clash))}")
    pattern = raw.get("source_ref_pattern")
    if pattern is not None:
        try:
            re.compile(pattern)
        except re.error as exc:
            raise SourceConfigError(f"source {name}: source_ref_pattern: {exc}") from exc
    ca = raw.get("ca_bundle")
    if ca is not None and not Path(ca).is_file():
        raise SourceConfigError(f"source {name}: ca_bundle {ca} is not a file")
    s = Source(
        name=name, title=str(raw.get("title") or name), method=method, url=str(req.get("url") or ""),
        headers={str(k): str(v) for k, v in (req.get("headers") or {}).items()},
        params={str(k): str(v) for k, v in (req.get("params") or {}).items()},
        json=req.get("json"), values=values, auth=auth, source_ref_pattern=pattern,
        allow_http=bool(raw.get("allow_http", False)), ca_bundle=ca,
        timeout_s=float(raw.get("timeout_s", 10)), read_timeout_s=float(raw.get("read_timeout_s", 30)),
    )
    # Every placeholder resolves, and the address is one Lancy may call.
    url = urlsplit(s.request({f: "x" for f in RECORD_FIELDS})["url"])
    if url.scheme not in ("http", "https") or not url.hostname:
        raise SourceConfigError(f"source {name}: the URL must be http:// or https:// with a host")
    if url.scheme == "http" and auth and not s.allow_http:
        raise SourceConfigError(f"source {name}: credentials over plain http:// need `allow_http: true`")
    return s


@lru_cache
def sources() -> dict[str, Source]:
    """The configured document sources by name; none without DOCUMENT_SOURCES.
    Raises SourceConfigError on a file that cannot be used."""
    path = settings().document_sources
    if path is None:
        return {}
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise SourceConfigError(f"{path}: {exc}") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("sources"), dict):
        raise SourceConfigError(f"{path}: a mapping `sources` of named sources")
    return {name: _source(name, spec) for name, spec in raw["sources"].items()}


def check_sources() -> None:
    """At the start: load the sources (raising on a bad file) and warn of
    credentials sent in clear text."""
    for s in sources().values():
        if s.auth and urlsplit(s.request({f: "x" for f in RECORD_FIELDS})["url"]).scheme == "http":
            logger.warning("document source %s: credentials sent over plain http:// (allow_http)", s.name)


def describe() -> list[dict]:
    """The sources for the administration: name, title, host, auth kind."""
    return [{"name": s.name, "title": s.title,
             "host": urlsplit(s.request({f: "x" for f in RECORD_FIELDS})["url"]).netloc,
             "auth": next(iter(s.auth), None)} for s in sources().values()]


# ── The cache ────────────────────────────────────────────────────────────────


def _root() -> Path:
    return settings().originals_cache_dir


def _suffix(filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    return suffix if _SUFFIX.fullmatch(suffix) else ""


def _path(content_hash: str, filename: str) -> Path:
    """`<root>/<ab>/<sha256><suffix>`: by content, with the file name's
    suffix, which Docling reads the format from."""
    if not _SHA256.fullmatch(content_hash):
        raise ValueError("not a SHA-256")
    return _root() / content_hash[:2] / f"{content_hash}{_suffix(filename)}"


def cached(content_hash: str, filename: str) -> Path | None:
    """The cached file with this hash (and the suffix of `filename`), marked
    as used now; None when not there. Blocking."""
    path = _path(content_hash, filename)
    try:
        os.utime(path)
    except FileNotFoundError:
        return None
    return path


def is_cached(content_hash: str, filename: str) -> bool:
    """Whether the file is cached, without counting as a use. Blocking."""
    return _path(content_hash, filename).is_file()


def keep(path: Path, content_hash: str, filename: str) -> Path:
    """Move a file whose hash is known (a pushed one, once indexed) into the
    cache, replacing nothing that is there already. Blocking."""
    target = _path(content_hash, filename)
    try:
        os.utime(target)
        path.unlink(missing_ok=True)
        return target
    except FileNotFoundError:
        pass  # not cached (or pruned just now): this file becomes the cached one
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(f"{target.name}.{uuid.uuid4().hex}.part")
    shutil.move(path, part)
    os.utime(part)
    part.replace(target)
    return target


def _excerpt(body: bytes, secrets: list[str]) -> str:
    """The first line of an error answer, or of its message when it is JSON
    (`[{"Message": ...}]` with a stack trace after it, `{"detail": ...}`)."""
    text = body[:4000].decode("utf-8", "replace").strip()
    try:
        payload = json.loads(text)
        payload = payload[0] if isinstance(payload, list) and payload else payload
        if isinstance(payload, dict):
            message = next((payload[k] for k in ("Message", "message", "detail", "error")
                            if isinstance(payload.get(k), str)), None)
            text = message or text
    except ValueError:
        pass
    lines = text.strip().splitlines()
    line = "".join(c for c in (lines[0] if lines else "") if c.isprintable())[:200]
    for s in secrets:
        if s:
            line = line.replace(s, "***")
    return f": {line}" if line else ""


def fetch(source_name: str | None, record: dict) -> Path:
    """The original of a version (`record`: content_hash, source_ref,
    doc_id, revision, version, filename): from the cache, else fetched from
    the source, checked against its hash and cached. Raises
    OriginalUnavailable. Blocking."""
    content_hash, filename = record["content_hash"], record["filename"]
    if path := cached(content_hash, filename):
        return path
    source = sources().get(source_name or "")
    if source is None:
        raise OriginalUnavailable("no_source", "the file is not kept here, and its knowledge base has no document source to "
                                               "fetch it from: push the version again")
    if not record.get("source_ref"):
        raise OriginalUnavailable("no_source", "the file is not kept here, and it was pushed without a reference to fetch "
                                               "it by (source_ref): push the version again")
    incoming = _root() / ".incoming"
    incoming.mkdir(parents=True, exist_ok=True)
    part = incoming / f"{uuid.uuid4().hex}.part"
    limit = settings().max_upload_mb * 2**20
    timeout = httpx.Timeout(source.timeout_s, read=source.read_timeout_s)
    subject = f"{record['doc_id']}/{record['revision']}/{record['version']}"
    try:
        with httpx.Client(timeout=timeout, verify=source.ca_bundle or True, follow_redirects=False,
                          transport=_transport) as client:
            for attempt in (1, 2):
                try:
                    digest = _download(client, source, record, part, limit)
                    break
                except OriginalUnavailable as exc:
                    if attempt == 2 or not exc.retry:
                        raise
                    logger.warning("%s from %s: %s; trying once more", subject, source.name, exc)
        if digest != content_hash:
            raise OriginalUnavailable("changed", f"the file in {source.title} is not the one indexed (its SHA-256 "
                                                 "differs): it has changed since it was pushed")
        return keep(part, content_hash, filename)
    finally:
        part.unlink(missing_ok=True)


def _download(client: httpx.Client, source: Source, record: dict, part: Path, limit: int) -> str:
    try:
        with client.stream(**source.request(record)) as response:
            if response.status_code != 200:
                detail = _excerpt(response.read(), source.secrets())
                status = response.status_code
                kind = "refused" if status in (401, 403) else "not_found" if status < 500 else "unreachable"
                raise OriginalUnavailable(kind, f"{source.title} answered HTTP {status}{detail}",
                                          retry=status in (502, 503, 504))
            digest, size = hashlib.sha256(), 0
            with part.open("wb") as out:
                for block in response.iter_bytes(_BLOCK):
                    size += len(block)
                    if size > limit:
                        raise OriginalUnavailable("too_large", f"the file in {source.title} is larger than "
                                                               f"{settings().max_upload_mb} MB")
                    digest.update(block)
                    out.write(block)
            return digest.hexdigest()
    except httpx.TimeoutException as exc:
        raise OriginalUnavailable("unreachable", f"{source.title} did not answer in time", retry=True) from exc
    except httpx.TransportError as exc:
        raise OriginalUnavailable("unreachable", f"{source.title} not reachable ({type(exc).__name__})",
                                  retry=True) from exc


def _entries() -> list[tuple[Path, float, int]]:
    """Every cached file: path, last use, size."""
    out = []
    root = _root()
    if not root.is_dir():
        return out
    for sub in root.iterdir():
        if not sub.is_dir() or sub.name.startswith("."):
            continue
        for f in sub.iterdir():
            if _CACHED.fullmatch(f.name):
                try:
                    st = f.stat()
                except FileNotFoundError:
                    continue
                out.append((f, st.st_mtime, st.st_size))
    return out


def prune(now: float | None = None) -> dict:
    """Remove files unused for ORIGINALS_CACHE_DAYS, then the least recently
    used while the cache is over ORIGINALS_CACHE_MAX_GB, and downloads left
    unfinished for a day. Returns how many files and bytes went. Blocking."""
    s, now = settings(), time.time() if now is None else now
    entries = sorted(_entries(), key=lambda e: e[1])
    removed, freed = 0, 0
    total = sum(e[2] for e in entries)
    for path, used, size in entries:
        if used >= now - s.originals_cache_days * 86400 and total <= s.originals_cache_max_gb * 2**30:
            break
        path.unlink(missing_ok=True)
        removed, freed, total = removed + 1, freed + size, total - size
    incoming = _root() / ".incoming"
    if incoming.is_dir():
        for f in incoming.iterdir():
            try:
                if f.stat().st_mtime < now - 86400:
                    f.unlink(missing_ok=True)
            except FileNotFoundError:
                pass
    return {"files": removed, "bytes": freed}


def forget(content_hashes: list[str]) -> None:
    """Remove these files from the cache (a deleted KB's). Blocking."""
    for h in content_hashes:
        if _SHA256.fullmatch(h):
            for f in (_root() / h[:2]).glob(f"{h}*"):
                if _CACHED.fullmatch(f.name):
                    f.unlink(missing_ok=True)


def clear() -> dict:
    """Empty the cache: every original is fetched again when it is next
    needed. Blocking."""
    entries = _entries()
    for path, _, _ in entries:
        path.unlink(missing_ok=True)
    return {"files": len(entries), "bytes": sum(e[2] for e in entries)}


def summary(hashes_by_kb: dict[str, set[str]] | None = None) -> dict:
    """The cache for the administration: files, bytes, oldest and newest use,
    the limits; with `hashes_by_kb` (the KBs' versions' hashes), files and
    bytes per KB. Blocking."""
    s = settings()
    entries = _entries()
    out = {
        "files": len(entries),
        "bytes": sum(e[2] for e in entries),
        "oldest_use": min((e[1] for e in entries), default=None),
        "newest_use": max((e[1] for e in entries), default=None),
        "max_bytes": int(s.originals_cache_max_gb * 2**30),
        "max_days": s.originals_cache_days,
    }
    if hashes_by_kb is not None:
        by_hash: dict[str, int] = {}
        for path, _, size in entries:
            by_hash[path.name[:64]] = by_hash.get(path.name[:64], 0) + size
        out["kbs"] = {kb: {"files": len(h & by_hash.keys()), "bytes": sum(by_hash[x] for x in h & by_hash.keys())}
                      for kb, h in hashes_by_kb.items()}
    return out


async def loop() -> None:
    """Prune the cache hourly while the API runs."""
    while True:
        try:
            pruned = await asyncio.to_thread(prune)
            if pruned["files"]:
                logger.info("originals cache: %d files (%d bytes) removed", pruned["files"], pruned["bytes"])
        except Exception:
            logger.exception("pruning the originals cache failed")
        await asyncio.sleep(_PRUNE_SECONDS)


def check(source_name: str, ref: str, filename: str = "file", expected: str | None = None) -> dict:
    """Fetch one file by its reference, as a view would, into a temporary
    file that is removed again: its size and SHA-256. Raises
    SourceConfigError or OriginalUnavailable. Blocking."""
    source = sources().get(source_name)
    if source is None:
        raise SourceConfigError(f"no document source {source_name!r} in {settings().document_sources}")
    source.check_ref(ref)
    record = {"source_ref": ref, "doc_id": "", "revision": "", "version": "", "filename": filename}
    incoming = _root() / ".incoming"
    incoming.mkdir(parents=True, exist_ok=True)
    part = incoming / f"{uuid.uuid4().hex}.part"
    timeout = httpx.Timeout(source.timeout_s, read=source.read_timeout_s)
    try:
        with httpx.Client(timeout=timeout, verify=source.ca_bundle or True, follow_redirects=False,
                          transport=_transport) as client:
            digest = _download(client, source, record, part, settings().max_upload_mb * 2**20)
        out = {"bytes": part.stat().st_size, "sha256": digest}
        if expected is not None:
            out["matches"] = digest == expected.lower()
        return out
    finally:
        part.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Check a document source (DOCUMENT_SOURCES) against its DMS")
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("check", help="fetch one file by its reference: size and SHA-256")
    c.add_argument("source")
    c.add_argument("source_ref")
    c.add_argument("--filename", default="file")
    c.add_argument("--sha256", help="the SHA-256 the file should have, e.g. a version's content_hash")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        check_sources()
        result = check(args.source, args.source_ref, args.filename, args.sha256)
    except (SourceConfigError, OriginalUnavailable, ValueError) as exc:
        raise SystemExit(f"{type(exc).__name__}: {exc}") from exc
    print(json.dumps(result))
    raise SystemExit(0 if result.get("matches", True) else 1)


if __name__ == "__main__":
    main()
