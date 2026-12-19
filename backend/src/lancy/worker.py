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
still marked running: the previous worker stopped during it. A cancel requested while a job runs takes effect at
its next step; a cancelled or failed job leaves no chunks of its version (the
API removes them).
"""

import asyncio
import logging

import httpx

from lancy import intake, originals, parsing, search
from lancy.config import settings
from lancy.embedding import document_embedder
from lancy.ingest import index_file

logger = logging.getLogger("lancy.worker")

POLL_S = 2.0
RETRY_S = POLL_S * 5
REPORT_ATTEMPTS = 5


class Cancelled(Exception):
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

    async def step(name: str) -> None:
        resp = (await api.post(f"/internal/jobs/{job['id']}/step", json={"step": name})).raise_for_status()
        if resp.json()["cancel"]:
            raise Cancelled

    path = await asyncio.to_thread(_source_file, job, version, source)
    meta = intake.chunk_meta(doc_id, revision, ver, version["metadata"])
    # The job's ID on its chunks: what a failed re-index wrote can be told apart (intake.fail_job).
    meta |= {"superseded": not version["current"], "invalid": version["status"] == "invalid",
             "ingest_job": job["id"]}
    await step("indexing")
    _, chunks, _, checks = await index_file(path, kb, intake.doc_path(doc_id, revision, ver, version["filename"]),
                                            store, embedder, os_client, meta, version["content_hash"])
    await step("superseding")
    current = await _report_indexed(api, job["id"], len(chunks), meta["related"], checks, parsing.profile())
    logger.info("%s %s/%s: %d chunks; current %s", doc_id, revision, ver, len(chunks),
                f"{current['revision']}/{current['version']}" if current else "none")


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


async def _report_failed(api: httpx.AsyncClient, job_id: str, error: str, cancelled: bool) -> None:
    """Tell the API a job did not finish, through an API restart. Should the
    API stay away, the job stays marked running until the worker's next start
    fails it."""
    for attempt in range(1, REPORT_ATTEMPTS + 1):
        try:
            (await api.post(f"/internal/jobs/{job_id}/failed",
                            json={"error": error, "cancelled": cancelled})).raise_for_status()
            return
        except httpx.HTTPError as exc:
            logger.warning("job %s: reporting its end failed (%s), attempt %d of %d",
                           job_id, exc, attempt, REPORT_ATTEMPTS)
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
                    cancelled = isinstance(exc, Cancelled)
                    if cancelled:
                        logger.info("job %s cancelled", job["id"])
                    else:
                        logger.exception("job %s failed", job["id"])
                    await _report_failed(api, job["id"], f"{type(exc).__name__}: {exc}", cancelled)
        finally:
            await os_client.close()
            await store.close_async()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    asyncio.run(main())
