"""DMS intake: documents pushed by the DMS, one file per document version.

A document is identified by its DMS document ID; a version by revision and
version within the revision (DMS ID + revision + version is unique and
stable). A push stores the file and queues a job; the ingest worker
(`lancy.worker`) indexes it. The API is the only process on the app database
(Turso locks the file per process): the worker claims jobs and reports their
end through the API's internal endpoints, which call `claim_job`,
`job_step`, `complete_job`, `fail_job` and `requeue_job` here. The current version of a document is the highest
revision, and within it the highest version, among those indexed and not set
invalid; Lancy keeps no other DMS state. Chunks of every other version carry
`superseded: true`, and chunks of an invalid version `invalid: true`; search
leaves both out unless asked for them.

Pushing the same file again with other metadata changes the metadata only:
set on the version's chunks without parsing, stored with the version; a
version still queued takes it when the worker claims it, one being indexed
at the end of its job. A changed `title` is the exception: it names the
document in each chunk's embedding (`parsing.doc_title`), so the version is
indexed again (from the parse cache).

In a KB with a document source (lancy.originals), a push can carry the
source's reference of the file (`source_ref`); once such a version is
indexed, its pushed file moves into the originals cache, and the original is
fetched from the source when it is needed again and no longer cached. A
version without a reference (a file from outside the DMS) keeps its file.
Pushing the same file with a reference the version does not hold yet records
it.

Deleting removes the chunks from search and keeps the row as a tombstone for
the audit trail. A push can ask for the document's other versions to be
deleted once the new one is indexed.

Metadata: a fixed set of fields as in Lancy 0.x's upload (`FIXED_FIELDS`),
stored on every chunk; anything else in `extra`, stored as pushed.
"""

import asyncio
import base64
import hashlib
import json
import re
import shutil
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import BinaryIO
from urllib.parse import quote, unquote

from opensearchpy import AsyncOpenSearch

from lancy import db, entity_linker, entity_queue, originals
from lancy.config import settings
from lancy.parsing import profile_id as parsing_profile_id
from lancy.parsing import with_parse

_BLOCK = 1 << 20

FIXED_FIELDS = (
    "title",
    "document_class",  # the level above the document type
    "document_type",  # the main type identifier
    "status",  # the DMS's own status, as pushed
    "author",
    "document_created_at",  # YYYY-MM-DD
    "document_released_at",  # YYYY-MM-DD
    "language",
    "external_url",  # deep link into the DMS
)


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def order_key(label: str) -> tuple:
    """Natural order of revision and version labels: "10" after "9", "C"
    after "B", "1.10" after "1.9"."""
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p.casefold()) for p in re.findall(r"\d+|\D+", label))


def check_segment(value: str, what: str) -> None:
    """Refuse a name that is not a path segment of its own: empty, `.`, `..`
    or with a control character. `quote` encodes slashes but leaves dots
    alone, so `..` would climb out of the KB's folder."""
    if value in ("", ".", "..") or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError(f"invalid {what}: {value!r}")


def check_version(doc_id: str, revision: str, version: str, filename: str) -> None:
    """Refuse IDs and a file name that would not stay inside the KB's folder."""
    for value, what in ((doc_id, "document ID"), (revision, "revision"), (version, "version")):
        check_segment(value, what)
    check_segment(Path(filename).name, "file name")


def doc_path(doc_id: str, revision: str, version: str, filename: str) -> str:
    """The `doc` of a pushed version's chunks: unique per version, readable,
    ending in the file name (keyword search reads its words)."""
    return "/".join(quote(p, safe=" ") for p in (doc_id, revision, version, Path(filename).name))


def file_path(kb: str, doc_id: str, revision: str, version: str, filename: str) -> Path:
    """Where a pushed file is kept: the source of its index, and of the
    citation viewer. Raises ValueError on a name that would leave the KB's
    folder."""
    check_segment(kb, "KB name")
    check_version(doc_id, revision, version, filename)
    root = settings().intake_dir / quote(kb, safe="")
    path = root / doc_path(doc_id, revision, version, filename)
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("path outside the KB's intake folder")
    return path


def original(kb: str, doc: str) -> Path | None:
    """The file a document's chunks came from, by their `doc`, where it is
    kept: a pushed version's in the intake folder, a corpus document's under
    `CORPUS_ROOT`. None when it is not there (`locate` also finds it in the
    originals cache). The path is checked to stay inside its folder; the
    caller checks that the KB has the document. Opens no database. Blocking."""
    s = settings()
    roots = [s.intake_dir / quote(kb, safe=""), *s.corpus_roots()]
    for root in roots:
        path = (root / doc).resolve()
        if path.is_relative_to(root.resolve()) and path.is_file():
            return path
    return None


def version_by_doc(kb: str, doc: str) -> dict | None:
    """The pushed version whose chunks carry this `doc`, or None (a corpus
    document, or none). Blocking."""
    parts = doc.split("/")
    if len(parts) != 4:
        return None
    v = get_version(kb, *(unquote(p) for p in parts[:3]))
    return v if v is not None and doc_path(v["doc_id"], v["revision"], v["version"], v["filename"]) == doc else None


@dataclass
class Original:
    """Where a document's original is: `path` when it is there now (kept,
    or cached); else, for a pushed version (`version`) in a KB with a
    document source (`source`), fetched by its reference."""
    path: Path | None
    version: dict | None
    source: str | None

    @property
    def available(self) -> bool:
        """There, or to be fetched; a fetch may still fail."""
        return self.path is not None or bool(self.version and self.version["source_ref"] and self.source)


def locate(kb: str, doc: str) -> Original:
    """Where a document's original is, without fetching it. Blocking."""
    path = original(kb, doc)
    v = version_by_doc(kb, doc)
    row = db.run(lambda con: con.execute("SELECT document_source FROM kb WHERE name = ?", (kb,)).fetchone())
    if path is None and v is not None:
        path = originals.cached(v["content_hash"], v["filename"])
    return Original(path, v, row[0] if row else None)


def open_original(kb: str, doc: str) -> Path:
    """A document's original: kept, cached, or fetched from the KB's
    document source. Raises originals.OriginalUnavailable. Blocking."""
    o = locate(kb, doc)
    if o.path is not None:
        return o.path
    if o.version is None:
        raise originals.OriginalUnavailable("no_source", "the original of this document is not kept")
    return originals.fetch(o.source, o.version)


def release_stored(kb: str, doc_id: str, revision: str, version: str) -> bool:
    """In a KB with a document source, an indexed version's pushed file moves
    into the originals cache once the version has a reference to fetch it by
    again; True when it moved. Blocking."""
    def tx(con):
        source = con.execute("SELECT document_source FROM kb WHERE name = ?", (kb,)).fetchone()
        v = con.execute("SELECT filename, content_hash, source_ref, status FROM document_version"
                        " WHERE kb = ? AND doc_id = ? AND revision = ? AND version = ?",
                        (kb, doc_id, revision, version)).fetchone()
        return source[0] if source else None, v
    source, v = db.run(tx)
    if not source or v is None or not v[2] or v[3] not in ("indexed", "invalid"):
        return False
    path = file_path(kb, doc_id, revision, version, v[0])
    if not path.is_file():
        return False
    originals.keep(path, v[1], v[0])
    return True


# Schemes that run code in the reader's browser: never a link, whatever
# EXTERNAL_URL_SCHEMES lists.
SCRIPT_SCHEMES = {"javascript", "data", "vbscript"}
_URL = re.compile(r"([a-z][a-z0-9+.-]*):\S+", re.IGNORECASE)


def check_external_url(url) -> None:
    """A link into the DMS, shown to every reader of the document: a scheme
    of EXTERNAL_URL_SCHEMES, no whitespace or control characters (browsers
    drop them inside a scheme, so "java\\tscript:" would pass a plain
    prefix check). Raises ValueError."""
    allowed = {s.strip().lower() for s in settings().external_url_schemes.split(",") if s.strip()} - SCRIPT_SCHEMES
    m = _URL.fullmatch(url) if isinstance(url, str) else None
    if m is None or any(ord(c) < 32 or ord(c) == 127 for c in url) or m.group(1).lower() not in allowed:
        raise ValueError(f"external_url must be a URL with one of the schemes {', '.join(sorted(allowed))}"
                         " (EXTERNAL_URL_SCHEMES)")


def split_metadata(metadata: dict) -> tuple[dict, dict, list[str]]:
    """The fixed fields, `extra` (everything else) and the related document IDs."""
    related = metadata.get("related") or []
    if not isinstance(related, list) or not all(isinstance(r, str) for r in related):
        raise ValueError("related must be a list of DMS document IDs")
    url = metadata.get("external_url")
    if url is not None:
        check_external_url(url)
    fixed = {k: metadata[k] for k in FIXED_FIELDS if metadata.get(k) is not None}
    extra = {k: v for k, v in metadata.items() if k not in FIXED_FIELDS and k != "related"}
    return fixed, extra, related


def chunk_meta(doc_id: str, revision: str, version: str, metadata: dict) -> dict:
    """The DMS fields on every chunk of a version. A new version's chunks are
    written superseded and become current when the worker has decided."""
    fixed, extra, related = split_metadata(metadata)
    return {
        "doc_id": doc_id,
        "revision": revision,
        "version": version,
        **fixed,
        "related": related,
        "extra": extra,
        "superseded": True,
        "invalid": False,
    }


# ── Push and jobs ────────────────────────────────────────────────────────────


def _sha256(source: BinaryIO) -> str:
    source.seek(0)
    digest = hashlib.sha256()
    while block := source.read(_BLOCK):
        digest.update(block)
    return digest.hexdigest()


def _title(metadata: dict) -> str:
    return " ".join(str(metadata.get("title") or "").split())


@dataclass
class Pushed:
    """What a push did: `job_id` of the job queued, or of the one already
    waiting with the same file; None when the version holds this file
    already. `metadata_changed`: the pushed metadata differs from the
    version's; for an indexed version the caller sets it
    (`update_metadata`), for a waiting one it is stored already."""
    job_id: str | None
    metadata_changed: bool = False
    # Other documents' versions with the same file ("doc_id/revision/version"),
    # not deleted: one file under several document IDs.
    same_file_as: list[str] = field(default_factory=list)
    # The push recorded a `source_ref` for a version that holds this file already.
    source_ref_recorded: bool = False


def push(
    kb: str, doc_id: str, revision: str, version: str, filename: str, source: BinaryIO, metadata: dict,
    delete_previous: bool, source_ref: str | None = None,
) -> Pushed:
    """Store a pushed file and queue its job. The same file again queues
    nothing: an indexed (or invalid) version reports changed metadata for
    the caller to set; a waiting version takes the new metadata at once,
    and a running job is marked to set it on its chunks at the end. The file
    is read in blocks, never whole, and appears under its name only once
    complete. A changed title queues the version again (see the module's
    docstring). `source_ref`: the document source's reference of the file
    (lancy.originals); the same file with another reference records it. Blocking."""
    split_metadata(metadata)  # rejects malformed metadata before anything is stored
    content_hash = _sha256(source)
    key = (kb, doc_id, revision, version)

    def tx(con) -> Pushed:
        twins = [f"{d}/{r}/{v}" for d, r, v in con.execute(
            "SELECT doc_id, revision, version FROM document_version"
            " WHERE kb = ? AND content_hash = ? AND doc_id != ? AND status != 'deleted' ORDER BY doc_id",
            (kb, content_hash, doc_id)).fetchall()]
        row = con.execute("SELECT content_hash, source_ref FROM document_version"
                          " WHERE kb = ? AND doc_id = ? AND revision = ? AND version = ?", key).fetchone()
        recorded = source_ref is not None and row is not None and row[0] == content_hash and row[1] != source_ref
        if recorded:
            con.execute("UPDATE document_version SET source_ref = ?, updated_at = ?"
                        " WHERE kb = ? AND doc_id = ? AND revision = ? AND version = ?", (source_ref, now(), *key))
        pushed = _push(con)
        pushed.same_file_as = twins
        pushed.source_ref_recorded = recorded
        return pushed

    def _push(con) -> Pushed:
        row = con.execute(
            "SELECT content_hash, status, metadata FROM document_version"
            " WHERE kb = ? AND doc_id = ? AND revision = ? AND version = ?",
            key,
        ).fetchone()
        same_file = row is not None and row[0] == content_hash
        changed = row is not None and json.loads(row[2]) != metadata
        retitled = row is not None and _title(json.loads(row[2])) != _title(metadata)
        if same_file and row[1] in ("indexed", "invalid") and not retitled:
            return Pushed(None, changed)
        if same_file and row[1] in ("indexed", "invalid"):
            # A new title: the version stays searchable as it is and is
            # indexed again from its stored file under the new name.
            con.execute("UPDATE document_version SET metadata = ?, updated_at = ?"
                        " WHERE kb = ? AND doc_id = ? AND revision = ? AND version = ?",
                        (json.dumps(metadata, ensure_ascii=False), now(), *key))
            job_id, _ = _queue_reindex(con, key, delete_previous=delete_previous)
            return Pushed(job_id, True)
        if same_file and row[1] == "pending":
            # The same file is waiting already: its job, not a second one.
            waiting = con.execute(
                "SELECT id, state FROM intake_job WHERE kb = ? AND doc_id = ? AND revision = ? AND version = ?"
                " AND state IN ('queued', 'running') ORDER BY created_at DESC LIMIT 1",
                key,
            ).fetchone()
            # A running job indexes under the title it was claimed with: a new title queues another.
            if waiting is not None and not (waiting[1] == "running" and retitled):
                if changed:
                    con.execute("UPDATE document_version SET metadata = ?, updated_at = ?"
                                " WHERE kb = ? AND doc_id = ? AND revision = ? AND version = ?",
                                (json.dumps(metadata, ensure_ascii=False), now(), *key))
                    if waiting[1] == "running":
                        con.execute("UPDATE intake_job SET metadata_stale = 1 WHERE id = ?", (waiting[0],))
                return Pushed(waiting[0], changed)
        path = file_path(kb, doc_id, revision, version, filename)
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        source.seek(0)
        try:
            with part.open("wb") as out:
                shutil.copyfileobj(source, out, _BLOCK)
            part.replace(path)
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        pushed = now()
        con.execute(
            """INSERT INTO document_version (kb, doc_id, revision, version, filename, content_hash, metadata,
                   status, pushed_at, updated_at, source_ref)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)
               ON CONFLICT (kb, doc_id, revision, version) DO UPDATE SET
                   filename = excluded.filename, content_hash = excluded.content_hash,
                   metadata = excluded.metadata, status = 'pending', error = NULL,
                   pushed_at = excluded.pushed_at, deleted_at = NULL, updated_at = excluded.updated_at,
                   source_ref = excluded.source_ref""",
            (kb, doc_id, revision, version, Path(filename).name, content_hash, json.dumps(metadata, ensure_ascii=False),
             pushed, pushed, source_ref),
        )
        job_id = uuid.uuid4().hex
        con.execute(
            """INSERT INTO intake_job (id, kb, doc_id, revision, version, delete_previous, state, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 'queued', ?)""",
            (job_id, kb, doc_id, revision, version, int(delete_previous), pushed),
        )
        return Pushed(job_id, same_file and changed)

    return db.run(tx)


def _queue_reindex(
    con, key: tuple, *, delete_previous: bool = False, skip_running: bool = False,
) -> tuple[str, bool]:
    """A re-index job for the version (kb, doc_id, revision, version), or
    the one waiting for it; returns (job_id, queued_now). With `skip_running`,
    a job already running counts as waiting (bulk re-index); without it, a
    running job does not, because a new title needs a job of its own after the
    running one finishes with the old title."""
    states = "('queued', 'running')" if skip_running else "('queued')"
    existing = con.execute(
        f"SELECT id, state FROM intake_job WHERE kb = ? AND doc_id = ? AND revision = ? AND version = ?"
        f" AND state IN {states} ORDER BY created_at DESC LIMIT 1",
        key,
    ).fetchone()
    if existing is not None:
        if delete_previous and existing[1] == "queued":
            con.execute("UPDATE intake_job SET delete_previous = 1 WHERE id = ?", (existing[0],))
        return existing[0], False
    job_id = uuid.uuid4().hex
    con.execute(
        "INSERT INTO intake_job (id, kb, doc_id, revision, version, delete_previous, state, created_at, reason)"
        " VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, 'reindex')", (job_id, *key, int(delete_previous), now()))
    return job_id, True


def _outdated(status: str, profile_id: str | None, current_profile_id: str) -> bool:
    """Failed, or indexed under another ingest profile."""
    return status == "failed" or profile_id != current_profile_id


def reindex_preview(kb: str, current_profile_id: str) -> dict[str, dict[str, int]]:
    """What a re-index would work from, for the `outdated` (and failed)
    versions and for `all`: `parsed` (the parse cache holds the parse, so
    only chunks and embeddings are made again), `file` (the file is here and
    is parsed again), `fetch` (fetched from the KB's document source first)
    and `missing` (neither: only a new push can index it). Blocking."""
    def tx(con):
        source = con.execute("SELECT document_source FROM kb WHERE name = ?", (kb,)).fetchone()
        return source[0] if source else None, con.execute(
            "SELECT doc_id, revision, version, filename, content_hash, source_ref, status, profile_id"
            " FROM document_version WHERE kb = ? AND status IN ('indexed', 'invalid', 'failed')", (kb,)).fetchall()
    source, rows = db.run(tx)
    parsed = with_parse({(r[4], Path(r[3]).suffix) for r in rows})
    fetchable = source in originals.sources()
    counts = {k: {"parsed": 0, "file": 0, "fetch": 0, "missing": 0} for k in ("outdated", "all")}
    for doc_id, revision, version, filename, content_hash, source_ref, status, profile_id in rows:
        if (content_hash, Path(filename).suffix) in parsed:
            origin = "parsed"
        elif (file_path(kb, doc_id, revision, version, filename).is_file()
              or originals.is_cached(content_hash, filename)):
            origin = "file"
        else:
            origin = "fetch" if fetchable and source_ref else "missing"
        counts["all"][origin] += 1
        counts["outdated"][origin] += _outdated(status, profile_id, current_profile_id)
    return counts


def queue_reindex(kb: str, current_profile_id: str, everything: bool) -> int:
    """Queue the KB's versions to be indexed again from their stored files:
    those indexed (or invalid) under another ingest profile than
    `current_profile_id`, and those that failed; with `everything`, every
    version that is not deleted or waiting already. Returns how many were
    queued. Blocking."""
    def tx(con) -> int:
        rows = con.execute(
            "SELECT doc_id, revision, version, status, profile_id FROM document_version"
            " WHERE kb = ? AND status IN ('indexed', 'invalid', 'failed')", (kb,)).fetchall()
        n = 0
        for doc_id, revision, version, status, pid in rows:
            if everything or _outdated(status, pid, current_profile_id):
                _, created = _queue_reindex(con, (kb, doc_id, revision, version), skip_running=True)
                if created:
                    n += 1
        return n
    return db.run(tx)


def _store_metadata(con, kb: str, doc_id: str, revision: str, version: str, metadata: dict) -> None:
    """The version's metadata, and the document's links from it (the latest
    push names them)."""
    con.execute("UPDATE document_version SET metadata = ?, updated_at = ?"
                " WHERE kb = ? AND doc_id = ? AND revision = ? AND version = ?",
                (json.dumps(metadata, ensure_ascii=False), now(), kb, doc_id, revision, version))
    con.execute("DELETE FROM document_link WHERE kb = ? AND doc_id = ?", (kb, doc_id))
    for r in split_metadata(metadata)[2]:
        con.execute("INSERT INTO document_link VALUES (?, ?, ?) ON CONFLICT DO NOTHING", (kb, doc_id, r))


async def _set_chunk_metadata(
    os_client: AsyncOpenSearch, kb: str, doc_id: str, revision: str, version: str, metadata: dict
) -> int:
    """Replace the DMS metadata on a version's chunks: the fixed fields (an
    absent one removed), `related` and `extra`. Returns the chunks updated."""
    fixed, extra, related = split_metadata(metadata)
    response = await os_client.update_by_query(
        index=settings().index,
        body={
            "query": _version_query(kb, doc_id, revision, version),
            "script": {
                "source": "for (f in params.fixed) { ctx._source.remove(f) } ctx._source.putAll(params.fields)",
                "params": {"fixed": list(FIXED_FIELDS), "fields": {**fixed, "related": related, "extra": extra}},
            },
        },
        params={"refresh": "true"},
    )
    return _checked("set metadata", response)["updated"]


async def update_metadata(
    os_client: AsyncOpenSearch, kb: str, doc_id: str, revision: str, version: str, metadata: dict
) -> int:
    """New metadata for an indexed version, without parsing: set on its
    chunks first, then stored, so that a failure leaves the old metadata in
    both and the same push can be repeated. Returns the chunks updated."""
    n = await _set_chunk_metadata(os_client, kb, doc_id, revision, version, metadata)
    await db.run_async(lambda con: _store_metadata(con, kb, doc_id, revision, version, metadata))
    if v := await asyncio.to_thread(get_version, kb, doc_id, revision, version):
        doc = doc_path(doc_id, revision, version, v["filename"])
        linked = await entity_linker.link_document(os_client, kb, doc)
        if linked["documents"] > 0:
            await asyncio.to_thread(entity_queue.enqueue_doc_summary, kb, doc, doc_id)
    return n


_JOB_COLUMNS = [
    "id", "kb", "doc_id", "revision", "version", "delete_previous", "state", "cancel_requested", "step", "error",
    "created_at", "started_at", "finished_at", "metadata_stale", "reason",
    "pages_done", "pages_total",
]


def _job(row) -> dict:
    job = dict(zip(_JOB_COLUMNS, row))
    job["delete_previous"] = bool(job["delete_previous"])
    job["cancel_requested"] = bool(job["cancel_requested"])
    job["metadata_stale"] = bool(job["metadata_stale"])
    return job


def get_job(job_id: str) -> dict | None:
    row = db.run(lambda con: con.execute(
        f"SELECT {', '.join(_JOB_COLUMNS)} FROM intake_job WHERE id = ?", (job_id,)).fetchone())
    return _job(row) if row else None


def cancel_job(job_id: str) -> dict | None:
    """A queued job is cancelled at once; a running one within
    seconds, unless its chunks are being written already."""
    def tx(con):
        queued = con.execute(
            "SELECT kb, doc_id, revision, version FROM intake_job WHERE id = ? AND state = 'queued'", (job_id,)
        ).fetchone()
        con.execute("UPDATE intake_job SET state = 'cancelled', finished_at = ? WHERE id = ? AND state = 'queued'",
                    (now(), job_id))
        if queued is not None:
            # Never indexed: the version records the cancel, as after a running job.
            con.execute(
                "UPDATE document_version SET status = 'failed', error = 'cancelled', updated_at = ?"
                " WHERE kb = ? AND doc_id = ? AND revision = ? AND version = ? AND status = 'pending'",
                (now(), *queued),
            )
        con.execute("UPDATE intake_job SET cancel_requested = 1 WHERE id = ? AND state = 'running'", (job_id,))
    db.run(tx)
    return get_job(job_id)


def claim_job(now_utc: datetime | None = None) -> dict | None:
    """Take the next queued job and mark it running (worker): the oldest
    push, else the oldest re-index, so re-indexing a KB never holds up what
    the DMS pushes. None while the worker is stopped or held by the night
    window. One worker takes jobs, so a document is never indexed by two jobs
    at once."""
    if not entity_queue.intake_allowed(now_utc):
        return None

    def tx(con):
        if _stopped(con):
            return None
        row = con.execute(
            f"SELECT {', '.join(_JOB_COLUMNS)} FROM intake_job WHERE state = 'queued'"
            " ORDER BY reason = 'reindex', created_at LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        con.execute("UPDATE intake_job SET state = 'running', started_at = ? WHERE id = ?", (now(), row[0]))
        return _job(row)

    job = db.run(tx)
    if job is None and entity_queue.is_intake_run_now():
        entity_queue.clear_intake_run_now()
    return job


_STOPPED_KEY = "ingest_stopped"


def _stopped(con) -> dict | None:
    row = con.execute("SELECT value FROM app_setting WHERE key = ?", (_STOPPED_KEY,)).fetchone()
    return json.loads(row[0]) if row else None


def stopped() -> dict | None:
    """Who stopped the ingest and when (`by`, `at`), or None while it is on.
    Kept in the database, so a restart does not start it again. Blocking."""
    return db.run(_stopped)


def set_stopped(on: bool, username: str) -> bool:
    """Stop the ingest: the worker takes no job, and puts the running one
    back in the queue (`requeue_job`); or start it again. False when it was
    so already. Blocking."""
    def tx(con) -> bool:
        if on == (_stopped(con) is not None):
            return False
        if on:
            t = now()
            con.execute("INSERT INTO app_setting VALUES (?, ?, ?)",
                        (_STOPPED_KEY, json.dumps({"at": t, "by": username}, ensure_ascii=False), t))
        else:
            con.execute("DELETE FROM app_setting WHERE key = ?", (_STOPPED_KEY,))
        return True
    return db.run(tx)


def requeue_job(job_id: str) -> str:
    """The worker gave up a running job, nothing written, because the ingest
    was stopped: back in the queue at its old place. A cancel requested
    meanwhile, or its version deleted, is for the caller to end the job by
    (`fail_job`). Returns the job's state now. Blocking."""
    def tx(con) -> str:
        con.execute(
            "UPDATE intake_job SET state = 'queued', started_at = NULL, step = NULL, pages_done = NULL,"
            " pages_total = NULL, metadata_stale = 0 WHERE id = ? AND state = 'running' AND cancel_requested = 0"
            " AND NOT EXISTS (SELECT 1 FROM document_version v WHERE v.kb = intake_job.kb"
            " AND v.doc_id = intake_job.doc_id AND v.revision = intake_job.revision"
            " AND v.version = intake_job.version AND v.status = 'deleted')", (job_id,))
        return con.execute("SELECT state FROM intake_job WHERE id = ?", (job_id,)).fetchone()[0]
    return db.run(tx)


def job_step(job_id: str, step: str, pages: tuple[int, int] | None = None) -> bool:
    """Record the running job's step and, while a PDF is parsed, its pages
    read and in all; False when a cancel was requested or
    the job is not running (unknown, or ended without the worker)."""
    def tx(con):
        con.execute("UPDATE intake_job SET step = ?, pages_done = ?, pages_total = ? WHERE id = ? AND state = 'running'",
                    (step, *(pages or (None, None)), job_id))
        row = con.execute("SELECT cancel_requested, state FROM intake_job WHERE id = ?", (job_id,)).fetchone()
        return row is not None and row[1] == "running" and not row[0]
    return db.run(tx)


def running_jobs() -> list[dict]:
    """The jobs marked running. Blocking."""
    rows = db.run(lambda con: con.execute(
        f"SELECT {', '.join(_JOB_COLUMNS)} FROM intake_job WHERE state = 'running' ORDER BY started_at").fetchall())
    return [_job(r) for r in rows]


def finish_job(job_id: str, state: str, error: str | None = None) -> None:
    db.run(lambda con: con.execute(
        "UPDATE intake_job SET state = ?, error = ?, step = NULL, pages_done = NULL, pages_total = NULL, finished_at = ? WHERE id = ?",
        (state, error, now(), job_id)))


# When the ingest worker last called the API's internal endpoints, in this
# API process: it polls while idle and reports in every few seconds while it
# prepares a document, so a long silence means it is not running. None until its first call since the API started.
_worker_contact: str | None = None


def worker_seen() -> None:
    global _worker_contact
    _worker_contact = now()


_QUEUE_COLUMNS = ", ".join(f"j.{c}" for c in _JOB_COLUMNS) + ", v.filename, v.metadata"
_QUEUE_FROM = ("FROM intake_job j LEFT JOIN document_version v"
               " ON v.kb = j.kb AND v.doc_id = j.doc_id AND v.revision = j.revision AND v.version = j.version")


def _queue_job(row) -> dict:
    """A job with its version's file name and title, for the queue view."""
    job = _job(row[:len(_JOB_COLUMNS)])
    filename, metadata = row[len(_JOB_COLUMNS):]
    job["filename"] = filename
    job["title"] = json.loads(metadata).get("title") if metadata else None
    return job


def _seconds(start: str, end: str) -> float:
    return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    s = sorted(values)
    mid = len(s) // 2
    return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2


def queue_overview(limit: int, finished_state: str | None = None) -> dict:
    """The intake queue as the admin sees it: whether the ingest is stopped, the worker's last
    contact, the running jobs, the next `limit` queued in the order the worker takes them
    (`claim_job`), the last day's outcomes with the median time a job ran
    and waited, and the last `limit` finished jobs (of `finished_state`
    only, if given), newest first. Blocking."""
    t = datetime.now(UTC)
    day_ago = (t - timedelta(days=1)).isoformat(timespec="milliseconds")
    hour_ago = (t - timedelta(hours=1)).isoformat(timespec="milliseconds")

    def read(con):
        running = con.execute(
            f"SELECT {_QUEUE_COLUMNS} {_QUEUE_FROM} WHERE j.state = 'running' ORDER BY j.started_at").fetchall()
        queued = dict(con.execute(
            "SELECT reason, count(*) FROM intake_job WHERE state = 'queued' GROUP BY reason").fetchall())
        upcoming = con.execute(
            f"SELECT {_QUEUE_COLUMNS} {_QUEUE_FROM} WHERE j.state = 'queued'"
            " ORDER BY j.reason = 'reindex', j.created_at LIMIT ?", (limit,)).fetchall()
        day = con.execute(
            "SELECT state, created_at, started_at, finished_at FROM intake_job WHERE finished_at >= ?",
            (day_ago,)).fetchall()
        where, args = ("j.finished_at IS NOT NULL", ()) if finished_state is None else \
            ("j.finished_at IS NOT NULL AND j.state = ?", (finished_state,))
        recent = con.execute(
            f"SELECT {_QUEUE_COLUMNS} {_QUEUE_FROM} WHERE {where} ORDER BY j.finished_at DESC LIMIT ?",
            (*args, limit)).fetchall()
        return _stopped(con), running, queued, upcoming, day, recent

    stop, running, queued, upcoming, day, recent = db.run(read)
    done = [r for r in day if r[0] == "done" and r[2]]
    nw = entity_queue.night_window()
    nw_holding = bool(nw.enabled and nw.include_intake and not entity_queue.in_window(nw, t))
    return {
        "now": t.isoformat(timespec="milliseconds"),
        "stopped": stop,
        "run_now": entity_queue.is_intake_run_now(),
        "night_window_holding": nw_holding,
        "night_window_next_start": entity_queue.next_window_start(nw, t) if nw_holding else None,
        "worker_contact": _worker_contact,
        "queued": {"total": sum(queued.values()), "pushes": sum(n for r, n in queued.items() if r != "reindex"),
                   "reindexes": queued.get("reindex", 0)},
        "running": [_queue_job(r) for r in running],
        "next": [_queue_job(r) for r in upcoming],
        "last_day": {
            **{s: sum(1 for r in day if r[0] == s) for s in ("done", "failed", "cancelled")},
            "done_last_hour": sum(1 for r in done if r[3] >= hour_ago),
            "median_run_seconds": _median([_seconds(r[2], r[3]) for r in done]),
            "median_wait_seconds": _median([_seconds(r[1], r[2]) for r in done]),
        },
        "finished": [_queue_job(r) for r in recent],
    }


# ── Document versions ────────────────────────────────────────────────────────

_VERSION_COLUMNS = [
    "kb", "doc_id", "revision", "version", "filename", "content_hash", "metadata", "status", "current", "chunks",
    "error", "pushed_at", "indexed_at", "deleted_at", "checks", "updated_at", "profile", "profile_id", "source_ref",
]


def _version(row) -> dict:
    v = dict(zip(_VERSION_COLUMNS, row))
    v["metadata"] = json.loads(v["metadata"])
    v["current"] = bool(v["current"])
    v["checks"] = json.loads(v["checks"]) if v["checks"] else None
    v["profile"] = json.loads(v["profile"]) if v["profile"] else None
    return v


def get_version(kb: str, doc_id: str, revision: str, version: str) -> dict | None:
    row = db.run(lambda con: con.execute(
        f"SELECT {', '.join(_VERSION_COLUMNS)} FROM document_version"
        " WHERE kb = ? AND doc_id = ? AND revision = ? AND version = ?",
        (kb, doc_id, revision, version)).fetchone())
    return _version(row) if row else None


STATUSES = ("pending", "indexed", "failed", "invalid", "deleted")


def list_versions(
    kb: str, doc_id: str | None = None, statuses: list[str] | None = None, current: bool | None = None,
    since: str | None = None,
) -> list[dict]:
    """The versions of the KB's documents, tombstones included, in natural
    order of document, revision and version; with `doc_id`, of one
    document; only those in `statuses`, current or not (`current`), changed
    after `since` (UTC, ISO 8601). Each with its related document IDs and the
    `doc` its chunks carry in the index. Blocking."""
    where, args = ["kb = ?"], [kb]
    if doc_id is not None:
        where.append("doc_id = ?")
        args.append(doc_id)
    if statuses:
        where.append(f"status IN ({', '.join('?' * len(statuses))})")
        args += statuses
    if current is not None:
        where.append("current = ?")
        args.append(int(current))
    if since is not None:
        where.append("updated_at > ?")
        args.append(since)

    def tx(con):
        rows = con.execute(
            f"SELECT {', '.join(_VERSION_COLUMNS)} FROM document_version WHERE {' AND '.join(where)}", args
        ).fetchall()
        links = con.execute("SELECT doc_id, related_id FROM document_link WHERE kb = ?"
                            + (" AND doc_id = ?" if doc_id is not None else ""),
                            (kb,) if doc_id is None else (kb, doc_id)).fetchall()
        files = con.execute("SELECT content_hash, doc_id, revision, version FROM document_version"
                            " WHERE kb = ? AND status != 'deleted' ORDER BY doc_id", (kb,)).fetchall()
        return rows, links, files
    rows, links, files = db.run(tx)
    by_hash: dict[str, list[tuple[str, str]]] = {}
    for h, d, r, v in files:
        by_hash.setdefault(h, []).append((d, f"{d}/{r}/{v}"))
    related: dict[str, list[str]] = {}
    for d, r in links:
        related.setdefault(d, []).append(r)
    versions = [_version(r) for r in rows]
    for v in versions:
        v["related"] = sorted(related.get(v["doc_id"], []))
        v["doc"] = doc_path(v["doc_id"], v["revision"], v["version"], v["filename"])  # its chunks' `doc`
        # The same file under other document IDs (its passages shown once in search).
        v["same_file_as"] = [] if v["status"] == "deleted" else [
            name for d, name in by_hash.get(v["content_hash"], []) if d != v["doc_id"]]
    return sorted(versions, key=lambda v: (v["doc_id"], order_key(v["revision"]), order_key(v["version"])))


def _sort_key(sort: str, updated_at: str, doc_id: str, revision: str, version: str) -> tuple:
    natural = (doc_id, order_key(revision), order_key(version))
    return natural if sort == "doc_id" else (updated_at, *natural)


def page(versions: list[dict], sort: str, cursor: str | None, limit: int | None) -> tuple[list[dict], str | None]:
    """One page of `versions`: in `sort` order ("doc_id": natural order of
    document, revision and version; "updated": oldest change first), after
    `cursor`, at most `limit`. Returns the page and the cursor of the next,
    None after the last. A cursor is opaque to the caller; raises ValueError
    for one that is not a cursor of this sort."""
    keyed = sorted(((_sort_key(sort, v["updated_at"] or "", v["doc_id"], v["revision"], v["version"]), v)
                    for v in versions), key=lambda kv: kv[0])
    if cursor is not None:
        try:
            cursor_sort, *last = json.loads(base64.urlsafe_b64decode(cursor.encode()))
            after = _sort_key(cursor_sort, *last)
        except (ValueError, TypeError) as exc:
            raise ValueError("not a cursor of this list") from exc
        if cursor_sort != sort:
            raise ValueError(f"the cursor is of the sort {cursor_sort!r}, not {sort!r}")
        keyed = [kv for kv in keyed if kv[0] > after]
    if limit is None or len(keyed) <= limit:
        return [v for _, v in keyed], None
    shown = [v for _, v in keyed[:limit]]
    last = shown[-1]
    position = [sort, last["updated_at"] or "", last["doc_id"], last["revision"], last["version"]]
    return shown, base64.urlsafe_b64encode(json.dumps(position).encode()).decode()


def queued_ahead(job: dict) -> int:
    """Jobs the worker takes before a queued one (pushes first, then
    re-indexes, each oldest first). Blocking."""
    if job["reason"] == "reindex":
        where, args = "reason != 'reindex' OR created_at < ?", (job["created_at"],)
    else:
        where, args = "reason != 'reindex' AND created_at < ?", (job["created_at"],)
    return db.run(lambda con: con.execute(
        f"SELECT count(*) FROM intake_job WHERE state = 'queued' AND ({where})", args).fetchone()[0])


def related_to(kb: str, doc_id: str) -> list[str]:
    """Documents linked to `doc_id` in either direction."""
    rows = db.run(lambda con: con.execute(
        "SELECT related_id FROM document_link WHERE kb = ? AND doc_id = ?"
        " UNION SELECT doc_id FROM document_link WHERE kb = ? AND related_id = ?",
        (kb, doc_id, kb, doc_id)).fetchall())
    return sorted(r[0] for r in rows)


def mark_indexed(kb: str, doc_id: str, revision: str, version: str, chunks: int, related: list[str],
                 checks: dict | None = None, profile: dict | None = None) -> None:
    """`checks`: the ingest quality checks (lancy.quality); `profile`: the
    ingest profile it was indexed under (lancy.parsing.profile). A version
    set invalid stays invalid when it is indexed again."""
    def tx(con):
        indexed = now()
        con.execute(
            "UPDATE document_version SET status = CASE WHEN status = 'invalid' THEN 'invalid' ELSE 'indexed' END,"
            " chunks = ?, error = NULL, indexed_at = ?, checks = ?, profile = ?, profile_id = ?,"
            " updated_at = ? WHERE kb = ? AND doc_id = ? AND revision = ? AND version = ?",
            (chunks, indexed, json.dumps(checks, ensure_ascii=False) if checks else None,
             json.dumps(profile) if profile else None, parsing_profile_id(profile) if profile else None,
             indexed, kb, doc_id, revision, version))
        # The latest push names the document's links.
        con.execute("DELETE FROM document_link WHERE kb = ? AND doc_id = ?", (kb, doc_id))
        for r in related:
            con.execute("INSERT INTO document_link VALUES (?, ?, ?) ON CONFLICT DO NOTHING", (kb, doc_id, r))
    db.run(tx)


def mark_failed(kb: str, doc_id: str, revision: str, version: str, error: str) -> None:
    db.run(lambda con: con.execute(
        "UPDATE document_version SET status = 'failed', error = ?, updated_at = ?"
        " WHERE kb = ? AND doc_id = ? AND revision = ? AND version = ? AND status != 'deleted'",
        (error, now(), kb, doc_id, revision, version)))


def set_invalid(kb: str, doc_id: str, revision: str, version: str, invalid: bool) -> None:
    """Set a version invalid (it stays indexed, never searched by default) or
    valid again. Call `refresh` afterwards."""
    old, new = ("indexed", "invalid") if invalid else ("invalid", "indexed")
    db.run(lambda con: con.execute(
        "UPDATE document_version SET status = ?, updated_at = ?"
        " WHERE kb = ? AND doc_id = ? AND revision = ? AND version = ? AND status = ?",
        (new, now(), kb, doc_id, revision, version, old)))


def _checked(action: str, response: dict) -> dict:
    """Raise when a by-query call left documents out. A version conflict
    raises in the client already (no `conflicts: proceed`)."""
    if failures := response.get("failures"):
        cause = failures[0].get("cause", {})
        raise RuntimeError(f"{action}: {len(failures)} documents failed, first: {cause.get('type')}: {cause.get('reason')}")
    if response.get("timed_out"):
        raise RuntimeError(f"{action}: timed out")
    return response


def _version_query(kb: str, doc_id: str, revision: str | None = None, version: str | None = None) -> dict:
    terms = [{"term": {"kb": kb}}, {"term": {"doc_id": doc_id}}]
    if revision is not None:
        terms += [{"term": {"revision": revision}}, {"term": {"version": version}}]
    return {"bool": {"filter": terms}}


async def refresh(os_client: AsyncOpenSearch, kb: str, doc_id: str) -> dict | None:
    """Decide the document's current version and set the chunk flags of every
    version to match. Returns the current version, or None."""
    versions = [v for v in await asyncio.to_thread(list_versions, kb, doc_id) if v["status"] in ("indexed", "invalid")]
    valid = [v for v in versions if v["status"] == "indexed"]
    current = max(valid, key=lambda v: (order_key(v["revision"]), order_key(v["version"])), default=None)
    index = settings().index
    for v in versions:
        is_current = current is not None and (v["revision"], v["version"]) == (current["revision"], current["version"])
        _checked("set version flags", await os_client.update_by_query(
            index=index,
            body={
                "query": _version_query(kb, doc_id, v["revision"], v["version"]),
                "script": {
                    "source": "ctx._source.superseded = params.superseded; ctx._source.invalid = params.invalid",
                    "params": {"superseded": not is_current, "invalid": v["status"] == "invalid"},
                },
            },
            params={"refresh": "true"},
        ))

    # A version that becomes current, or stops being current, has changed.
    is_it = "(? IS NOT NULL AND revision = ? AND version = ?)"
    key = (current["revision"], current["revision"], current["version"]) if current else (None, None, None)
    await db.run_async(lambda con: con.execute(
        f"UPDATE document_version SET updated_at = CASE WHEN current != {is_it} THEN ? ELSE updated_at END,"
        f" current = {is_it} WHERE kb = ? AND doc_id = ?",
        (*key, now(), *key, kb, doc_id)))
    return current


async def delete_chunks(
    os_client: AsyncOpenSearch, kb: str, doc_id: str, revision: str | None = None, version: str | None = None
) -> int:
    """Remove the chunks of a document, or of one of its versions, from the
    index. Before the first chunk is written there is no index, and nothing
    to remove."""
    response = await os_client.delete_by_query(
        index=settings().index, body={"query": _version_query(kb, doc_id, revision, version)},
        params={"refresh": "true", "ignore_unavailable": "true"},
    )
    return _checked("delete chunks", response)["deleted"]


async def complete_job(os_client: AsyncOpenSearch, job: dict, chunks: int, related: list[str],
                       checks: dict | None = None, profile: dict | None = None) -> dict | None:
    """The worker has indexed a job's version: record it with its quality
    checks, set metadata pushed while it ran, decide the current version,
    delete the document's other versions if the push asked for it, finish the
    job. Returns the current version."""
    kb, doc_id, revision, version = job["kb"], job["doc_id"], job["revision"], job["version"]
    v = await asyncio.to_thread(get_version, kb, doc_id, revision, version)
    if v is None or v["status"] == "deleted":
        # Deleted while the job ran: what it wrote goes too.
        await delete_chunks(os_client, kb, doc_id, revision, version)
        await asyncio.to_thread(finish_job, job["id"], "cancelled")
        return await refresh(os_client, kb, doc_id)
    if (await asyncio.to_thread(get_job, job["id"]))["metadata_stale"]:
        # The worker wrote the metadata it claimed the job with; the version holds newer.
        metadata = (await asyncio.to_thread(get_version, kb, doc_id, revision, version))["metadata"]
        await _set_chunk_metadata(os_client, kb, doc_id, revision, version, metadata)
        related = split_metadata(metadata)[2]
    await asyncio.to_thread(mark_indexed, kb, doc_id, revision, version, chunks, related, checks, profile)
    await asyncio.to_thread(release_stored, kb, doc_id, revision, version)
    current = await refresh(os_client, kb, doc_id)
    doc = doc_path(doc_id, revision, version, v["filename"])
    linked = await entity_linker.link_document(os_client, kb, doc)
    if linked["documents"] > 0:
        await asyncio.to_thread(entity_queue.enqueue_doc_summary, kb, doc, doc_id)
    if job["delete_previous"]:
        for other in await asyncio.to_thread(list_versions, kb, doc_id):
            if (other["revision"], other["version"]) != (revision, version) and other["status"] != "deleted":
                await delete(os_client, kb, doc_id, other["revision"], other["version"])
    await asyncio.to_thread(finish_job, job["id"], "done")
    return current


async def fail_job(os_client: AsyncOpenSearch, job: dict, error: str, cancelled: bool) -> None:
    """A job did not finish. A push: no chunks of its version stay, the
    version records the error, the current version is decided without it.

    A re-index that wrote nothing (it failed before writing, or was
    cancelled, which takes effect before the write or after all of it) leaves the version as
    it was and records the error. One that wrote and did not finish (its
    chunks carry its ID) may have left both the old and the new chunks: like
    a push, it leaves none, and the version is failed (re-indexed again from
    its stored file)."""
    kb, doc_id, revision, version = job["kb"], job["doc_id"], job["revision"], job["version"]
    if job.get("reason") == "reindex":
        written = 0 if cancelled else (await os_client.count(
            index=settings().index, params={"ignore_unavailable": "true"},
            body={"query": {"bool": {"filter": [*_version_query(kb, doc_id, revision, version)["bool"]["filter"],
                                                {"term": {"ingest_job": job["id"]}}]}}}))["count"]
        if not written:
            message = "re-index cancelled" if cancelled else f"re-index failed: {error}"
            await db.run_async(lambda con: con.execute(
                "UPDATE document_version SET error = ?, updated_at = ?"
                " WHERE kb = ? AND doc_id = ? AND revision = ? AND version = ?",
                (message, now(), kb, doc_id, revision, version)))
            await asyncio.to_thread(finish_job, job["id"], "cancelled" if cancelled else "failed",
                                    None if cancelled else error)
            return
    await delete_chunks(os_client, kb, doc_id, revision, version)
    await asyncio.to_thread(mark_failed, kb, doc_id, revision, version, "cancelled" if cancelled else error)
    await refresh(os_client, kb, doc_id)
    await asyncio.to_thread(finish_job, job["id"], "cancelled" if cancelled else "failed", None if cancelled else error)


async def delete(
    os_client: AsyncOpenSearch, kb: str, doc_id: str, revision: str | None = None, version: str | None = None
) -> int:
    """Delete a document, or one version: chunks out of the index, rows kept
    as tombstones, the current version decided again. Returns the number of
    versions deleted."""
    await delete_chunks(os_client, kb, doc_id, revision, version)

    def tx(con):
        where = "kb = ? AND doc_id = ? AND status != 'deleted'"
        args: tuple = (kb, doc_id)
        if revision is not None:
            where += " AND revision = ? AND version = ?"
            args += (revision, version)
        gone_docs = [
            doc_path(doc_id, r[0], r[1], r[2])
            for r in con.execute(f"SELECT revision, version, filename FROM document_version WHERE {where}", args).fetchall()
        ]
        t = now()
        con.execute(f"UPDATE document_version SET status = 'deleted', current = 0, deleted_at = ?, updated_at = ?"
                    f" WHERE {where}", (t, t, *args))
        # Nothing indexes a deleted version again.
        con.execute(f"UPDATE intake_job SET state = 'cancelled', finished_at = ? WHERE state = 'queued' AND"
                    f" {where.replace(" AND status != 'deleted'", '')}", (t, *args))
        return len(gone_docs), gone_docs
    n, gone_docs = await db.run_async(tx)
    if gone_docs:
        await asyncio.to_thread(entity_linker.unlink_documents, kb, gone_docs)
    await refresh(os_client, kb, doc_id)
    return n


# Documents per delete-by-query call of `delete_documents`.
_DELETE_BATCH = 500


async def delete_documents(os_client: AsyncOpenSearch, kb: str, docs: list[str]) -> dict[str, int]:
    """Delete many documents at once, each by its `doc` in the index: pushed
    versions, as `delete` does (a queued one never starts, a running one is
    cancelled), and documents of the corpus ingest, which have no record.
    Where a deleted version was the current one and others remain, the
    current version is decided again. Returns the versions, corpus documents
    and chunks deleted. The chunks go first, so a failure leaves the records
    in place to delete again."""
    wanted = set(docs)
    versions = await asyncio.to_thread(list_versions, kb)
    gone = [v for v in versions if v["doc"] in wanted and v["status"] != "deleted"]
    names = sorted(wanted - {v["doc"] for v in versions if v["status"] == "deleted"})
    chunks, corpus = 0, 0
    recorded = {v["doc"] for v in gone}
    for i in range(0, len(names), _DELETE_BATCH):
        batch = names[i:i + _DELETE_BATCH]
        query = {"bool": {"filter": [{"term": {"kb": kb}}, {"terms": {"doc": batch}}]}}
        if unrecorded := [d for d in batch if d not in recorded]:
            found = await os_client.search(
                index=settings().index, params={"ignore_unavailable": "true"},
                body={"size": 0, "query": {"bool": {"filter": [{"term": {"kb": kb}}, {"terms": {"doc": unrecorded}}]}},
                      "aggs": {"docs": {"terms": {"field": "doc", "size": _DELETE_BATCH}}}})
            corpus += len(found["aggregations"]["docs"]["buckets"])
        chunks += _checked("delete chunks", await os_client.delete_by_query(
            index=settings().index, body={"query": query}, params={"refresh": "true", "ignore_unavailable": "true"},
        ))["deleted"]

    def tx(con) -> None:
        t = now()
        for v in gone:
            key = (kb, v["doc_id"], v["revision"], v["version"])
            where = "kb = ? AND doc_id = ? AND revision = ? AND version = ?"
            con.execute("UPDATE document_version SET status = 'deleted', current = 0, deleted_at = ?, updated_at = ?"
                        f" WHERE {where}", (t, t, *key))
            con.execute("UPDATE intake_job SET state = 'cancelled', finished_at = ?"
                        f" WHERE state = 'queued' AND {where}", (t, *key))
            con.execute(f"UPDATE intake_job SET cancel_requested = 1 WHERE state = 'running' AND {where}", key)
    await db.run_async(tx)
    if names:
        await asyncio.to_thread(entity_linker.unlink_documents, kb, names)
    left = {v["doc_id"] for v in versions if v["status"] in ("indexed", "invalid") and v["doc"] not in wanted}
    for doc_id in sorted({v["doc_id"] for v in gone if v["current"]} & left):
        await refresh(os_client, kb, doc_id)
    return {"versions": len(gone), "corpus_documents": corpus, "chunks": chunks}
