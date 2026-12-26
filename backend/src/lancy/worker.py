"""Ingest worker: indexes the documents pushed through the DMS intake.

    WORKER_TOKEN=… python -m lancy.worker

The API is the only process on the app database (Turso locks the file per
process), so the worker never opens it: it claims jobs and reports their end
through the API's internal endpoints (`API_URL`, `WORKER_TOKEN`), reads the
pushed file from the intake folder, and writes the chunks to OpenSearch. In a
KB with a document source (lancy.originals) a re-index may find the pushed
file gone: it reads the originals cache, else the parse cache, and fetches the
file from the source only when neither holds it. One
job at a time, so a document is never indexed by two jobs at once. A job
pushes a version, or re-indexes one from its stored file; either way the
version's chunks are replaced, not added to (`ingest.index_file`). Chunks are
written with the version's flags as they stand (a new version superseded,
the current one current, so re-indexing it never hides it); the API decides
the current version when the worker reports the job indexed, with the ingest
profile it was indexed under. As it starts, the worker has the API fail any job
still marked running: the previous worker stopped during it. A cancelled or
failed job leaves no chunks of its version (the API removes them).

While a document is prepared (parsed, chunked, embedded; the long part) the
worker reports to the API every few seconds, with the pages read, and hears
whether the job was cancelled or the ingest stopped. For either, or once the
job is over its time limit (`INGEST_JOB_TIMEOUT_S`), it gives the job up:
nothing is written yet. Python cannot end the thread a parser or model call
runs in, so the worker then replaces itself with a new process, which loads
the models again and takes the next job. Writing the chunks is short and is
never interrupted.
"""

import asyncio
import logging
import os
import sys
import time
from collections.abc import Awaitable, Callable, Coroutine
from typing import NoReturn

import httpx

from lancy import ingest, intake, originals, parsing, search, tables
from lancy.config import settings
from lancy.embedding import document_embedder

logger = logging.getLogger("lancy.worker")

POLL_S = 2.0
RETRY_S = POLL_S * 5
REPORT_ATTEMPTS = 5
REPORT_S = 5.0  # between two progress reports


class GivenUp(Exception):
    """A running job given up before anything was written. `restart`: its
    thread may still be at work, so the worker replaces itself."""
    restart = False


class Cancelled(GivenUp):
    pass


class Stopped(GivenUp):
    pass


class JobTimeout(GivenUp):
    pass


def _source_file(job: dict, version: dict, source: str | None):
    """The file to index: the pushed one, kept; else the cached original;
    else, when the parse cache holds the parse, the pushed file's path all
    the same (parsing reads the cache by the hash); else the original
    fetched from the KB's document source. Blocking."""
    path = intake.file_path(job["kb"], job["doc_id"], job["revision"], job["version"], version["filename"])
    if path.is_file():
        return path
    if cached := originals.cached(version["content_hash"], version["filename"]):
        return cached
    if parsing.is_cached(path, version["content_hash"]):
        return path
    return originals.fetch(source, version)


async def run_job(api: httpx.AsyncClient, job: dict, version: dict, store, embedder, os_client,
                  source: str | None = None) -> None:
    kb, doc_id, revision, ver = job["kb"], job["doc_id"], job["revision"], job["version"]

    async def step(name: str, pages: tuple[int, int] | None = None, stoppable: bool = True) -> None:
        resp = (await api.post(f"/internal/jobs/{job['id']}/step", json={"step": name, "pages": pages})).raise_for_status()
        answer = resp.json()
        if answer["cancel"]:
            raise Cancelled
        if answer["stop"] and stoppable:
            raise Stopped

    path = await asyncio.to_thread(_source_file, job, version, source)
    meta = intake.chunk_meta(doc_id, revision, ver, version["metadata"])
    # The job's ID on its chunks: what a failed re-index wrote can be told apart (intake.fail_job).
    meta |= {"superseded": not version["current"], "invalid": version["status"] == "invalid",
             "ingest_job": job["id"]}
    await step("indexing")
    doc = intake.doc_path(doc_id, revision, ver, version["filename"])
    prepared = await _watched(ingest.prepare(path, kb, doc, embedder, meta, version["content_hash"]), step)
    await ingest.write(prepared.chunks, kb, doc, store, os_client)
    await step("superseding", stoppable=False)
    n = len(prepared.chunks)
    current = await _report_indexed(api, job["id"], n, meta["related"], prepared.checks, parsing.profile())
    logger.info("%s %s/%s: %d chunks; current %s", doc_id, revision, ver, n,
                f"{current['revision']}/{current['version']}" if current else "none")


async def _watched(preparing: Coroutine[None, None, ingest.Prepared],
                   step: Callable[..., Awaitable[None]]) -> ingest.Prepared:
    """Wait for a document to be prepared, reporting the progress every few
    seconds; gives it up when the job is cancelled, the ingest stopped or the
    time limit reached. An API that is away for a moment does not end it."""
    limit = settings().ingest_job_timeout_s
    deadline = time.monotonic() + limit
    work = asyncio.create_task(preparing)
    try:
        while True:
            await asyncio.wait({work}, timeout=max(0, min(REPORT_S, deadline - time.monotonic())))
            if work.done():
                return work.result()
            pages = tables.pages_read
            if time.monotonic() >= deadline:
                raise JobTimeout(f"not indexed within {limit:.0f} s (INGEST_JOB_TIMEOUT_S)"
                                 + (f"; stopped at page {pages[0]} of {pages[1]}" if pages else ""))
            try:
                await step("indexing", pages)
            except httpx.HTTPError as exc:
                logger.warning("progress not reported (%s)", exc)
    except GivenUp as exc:
        exc.restart = True
        raise
    finally:
        work.cancel()


def _replace_process() -> NoReturn:
    """Start the worker anew in this process (same PID, so a container keeps
    running): ends every thread, however stuck, and frees the GPU memory."""
    logger.info("restarting to end the job's threads")
    for fd in os.listdir("/proc/self/fd"):
        if int(fd) > 2:
            try:
                os.set_inheritable(int(fd), False)
            except OSError:  # the listing's own, closed by now
                pass
    os.execv(sys.executable, [sys.executable, *sys.orig_argv[1:]])


async def _report_indexed(api: httpx.AsyncClient, job_id: str, chunks: int, related: list[str],
                          checks: dict, profile: dict) -> dict | None:
    """Tell the API a job's chunks are in the index, with the quality checks
    and the ingest profile, through an API restart."""
    for attempt in range(1, REPORT_ATTEMPTS + 1):
        try:
            resp = (await api.post(f"/internal/jobs/{job_id}/indexed",
                                   json={"chunks": chunks, "related": related, "checks": checks,
                                         "profile": profile})).raise_for_status()
            return resp.json()["current"]
        except httpx.HTTPError as exc:
            if (isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code < 500) or attempt == REPORT_ATTEMPTS:
                raise
            logger.warning("job %s: reporting indexed failed (%s), attempt %d of %d",
                           job_id, exc, attempt, REPORT_ATTEMPTS)
            await asyncio.sleep(RETRY_S)
    return None


async def _report_end(api: httpx.AsyncClient, job_id: str, exc: Exception) -> None:
    """Tell the API a job did not finish: cancelled, back in the queue (the
    ingest stopped) or failed; through an API restart. Should the API stay
    away, the job stays marked running until the worker's next start fails it."""
    for attempt in range(1, REPORT_ATTEMPTS + 1):
        try:
            if isinstance(exc, Stopped):
                resp = await api.post(f"/internal/jobs/{job_id}/requeue")
            else:
                resp = await api.post(f"/internal/jobs/{job_id}/failed", json={
                    "error": f"{type(exc).__name__}: {exc}", "cancelled": isinstance(exc, Cancelled)})
            resp.raise_for_status()
            return
        except httpx.HTTPError as error:
            logger.warning("job %s: reporting its end failed (%s), attempt %d of %d",
                           job_id, error, attempt, REPORT_ATTEMPTS)
            await asyncio.sleep(RETRY_S)
    logger.error("job %s: end not reported; failed at the worker's next start", job_id)


async def _fail_interrupted(api: httpx.AsyncClient) -> None:
    """Fail the jobs the previous worker left running; waits for the API."""
    while True:
        try:
            failed = (await api.post("/internal/jobs/interrupted")).raise_for_status().json()["failed"]
        except httpx.HTTPError as exc:
            logger.warning("API not reachable (%s); retrying", exc)
            await asyncio.sleep(RETRY_S)
            continue
        if failed:
            logger.warning("%d job(s) interrupted by the previous worker's stop marked failed", failed)
        return


async def main() -> None:
    s = settings()
    if s.worker_token is None:
        raise SystemExit("WORKER_TOKEN is not set: the worker cannot reach the API's job endpoints")
    store = search.document_store()
    os_client = search.client()
    embedder = document_embedder()
    headers = {"Authorization": f"Bearer {s.worker_token.get_secret_value()}"}
    async with httpx.AsyncClient(base_url=f"{s.api_url.rstrip('/')}/api/v1", headers=headers, timeout=120) as api:
        try:
            await search.ensure_mapping(os_client)
            originals.check_sources()  # a document source file that cannot be used stops the worker at once
            await _fail_interrupted(api)
            logger.info("waiting for jobs at %s", s.api_url)
            while True:
                try:
                    resp = (await api.post("/internal/jobs/claim")).raise_for_status()
                except httpx.HTTPError as exc:
                    # The API restarting, or a proxy's 502 meanwhile, is no
                    # reason to stop; it is logged.
                    logger.warning("API not reachable (%s); retrying", exc)
                    await asyncio.sleep(RETRY_S)
                    continue
                if resp.status_code == 204:
                    await asyncio.sleep(POLL_S)
                    continue
                claimed = resp.json()
                job, version = claimed["job"], claimed["version"]
                try:
                    await run_job(api, job, version, store, embedder, os_client, claimed.get("document_source"))
                except Exception as exc:
                    # The API records the error and removes the version's
                    # chunks; the worker goes on with the next job.
                    if isinstance(exc, (Cancelled, Stopped)):
                        logger.info("job %s given up: %s", job["id"], type(exc).__name__.lower())
                    else:
                        logger.exception("job %s failed", job["id"])
                    await _report_end(api, job["id"], exc)
                    if isinstance(exc, GivenUp) and exc.restart:
                        _replace_process()
        finally:
            await os_client.close()
            await store.close_async()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    asyncio.run(main())
