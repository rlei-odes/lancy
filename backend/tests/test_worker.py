"""The ingest worker's side of a job: progress, the time limit, a cancel or a
stop while a document is prepared, and the queue's stop and start."""

import asyncio
import threading

import httpx
import pytest
from fastapi.testclient import TestClient

from lancy import api, auth, clients, intake, tables, worker
from lancy.config import settings

PASSWORD = "correct horse battery"
W = {"Authorization": "Bearer worker-secret"}


@pytest.fixture
def queue(app_db, monkeypatch, tmp_path):
    """An admin's client and a KB with two pushes waiting; the search index is left out."""
    monkeypatch.setenv("INTAKE_DIR", str(tmp_path / "intake"))
    monkeypatch.setenv("WORKER_TOKEN", "worker-secret")
    settings.cache_clear()
    monkeypatch.setattr(clients, "os_client", None)

    async def nothing(*args, **kwargs):
        return None

    monkeypatch.setattr(intake, "delete_chunks", nothing)
    monkeypatch.setattr(intake, "refresh", nothing)
    client = TestClient(api.app)
    auth.create_local_user("admin", PASSWORD, "Admin", ["qm"], is_admin=True)
    token = client.post("/api/v1/auth/login", json={"username": "admin", "password": PASSWORD}).json()["token"]
    client.cookies.clear()
    client.headers["Authorization"] = f"Bearer {token}"
    client.put("/api/v1/admin/kbs/a", json={"title": "A"})
    jobs = [client.put(f"/api/v1/kbs/a/documents/{d}/revisions/A/versions/1",
                       files={"file": (f"{d}.pdf", f"%PDF {d}".encode(), "application/pdf")}).json()["job_id"]
            for d in ("D-1", "D-2")]
    return client, jobs


def _claim(client) -> str | None:
    r = client.post("/api/v1/internal/jobs/claim", headers=W)
    return None if r.status_code == 204 else r.json()["job"]["id"]


def _stop(client, stopped: bool) -> dict:
    return client.put("/api/v1/admin/ingest", json={"stopped": stopped}).json()


def _states(jobs) -> list[str]:
    return [intake.get_job(j)["state"] for j in jobs]


def test_progress_reaches_the_queue_view(queue):
    client, (first, _) = queue
    assert _claim(client) == first
    client.post(f"/api/v1/internal/jobs/{first}/step", headers=W, json={"step": "indexing", "pages": [165, 240]})
    [running] = client.get("/api/v1/admin/jobs").json()["running"]
    assert (running["step"], running["pages_done"], running["pages_total"]) == ("indexing", 165, 240)
    # Parsed: the pages go, the step stays.
    client.post(f"/api/v1/internal/jobs/{first}/step", headers=W, json={"step": "indexing"})
    [running] = client.get("/api/v1/admin/jobs").json()["running"]
    assert (running["step"], running["pages_done"]) == ("indexing", None)


def test_a_stopped_ingest_starts_no_job_and_keeps_the_running_one_first(queue):
    client, jobs = queue
    assert _claim(client) == jobs[0]
    assert _stop(client, True)["stopped"]["by"] == "admin"
    _stop(client, True)  # again: nothing changes, nothing logged
    step = client.post(f"/api/v1/internal/jobs/{jobs[0]}/step", headers=W, json={"step": "indexing"}).json()
    assert step == {"cancel": False, "stop": True}
    assert client.post(f"/api/v1/internal/jobs/{jobs[0]}/requeue", headers=W).json() == {"state": "queued"}
    assert _claim(client) is None
    q = client.get("/api/v1/admin/jobs").json()
    assert q["stopped"]["by"] == "admin" and q["running"] == [] and [j["id"] for j in q["next"]] == jobs

    assert _stop(client, False) == {"stopped": None}
    assert _claim(client) == jobs[0]
    events = client.get("/api/v1/admin/events", params={"kind": "admin"}).json()["events"]
    assert [e["outcome"] for e in events] == ["ingest_started", "ingest_stopped"]


def test_a_job_cancelled_while_the_ingest_stops_is_not_queued_again(queue):
    client, jobs = queue
    _claim(client)
    _stop(client, True)
    client.post(f"/api/v1/jobs/{jobs[0]}/cancel")
    assert client.post(f"/api/v1/internal/jobs/{jobs[0]}/requeue", headers=W).json() == {"state": "cancelled"}
    assert _states(jobs) == ["cancelled", "queued"]


def test_only_an_admin_stops_the_ingest(queue):
    client, _ = queue
    auth.create_local_user("reader", PASSWORD, "Reader", ["qm"], is_admin=False)
    token = client.post("/api/v1/auth/login", json={"username": "reader", "password": PASSWORD}).json()["token"]
    client.cookies.clear()
    r = client.put("/api/v1/admin/ingest", json={"stopped": True}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 403 and intake.stopped() is None


@pytest.fixture
def hanging(monkeypatch):
    """Preparing a document hangs in a thread, at page 165 of 240, until the test ends."""
    release = threading.Event()

    async def prepare(*args, **kwargs):
        tables.pages_read = (165, 240)
        await asyncio.to_thread(release.wait, 30)

    monkeypatch.setattr(worker.ingest, "prepare", prepare)
    monkeypatch.setattr(worker, "REPORT_S", 0.02)
    yield release
    release.set()
    tables.pages_read = None


def _run_claimed(client, release, meanwhile=None) -> worker.GivenUp:
    """Run the next job as the worker does, `meanwhile` once it is under way; how it was given up."""
    async def run():
        transport = httpx.ASGITransport(app=api.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://api/api/v1", headers=W) as internal:
            claimed = (await internal.post("/internal/jobs/claim")).json()
            running = asyncio.create_task(worker.run_job(internal, claimed["job"], claimed["version"], None, None, None))
            if meanwhile:
                await asyncio.sleep(0.1)
                await asyncio.to_thread(meanwhile, claimed["job"]["id"])
            try:
                with pytest.raises(worker.GivenUp) as given_up:
                    await asyncio.wait_for(running, 10)
                await worker._report_end(internal, claimed["job"]["id"], given_up.value)
                return given_up.value
            finally:
                release.set()  # the loop waits for its threads as it closes
    return asyncio.run(run())


def test_a_job_over_the_time_limit_fails_and_the_next_one_starts(queue, hanging, monkeypatch):
    client, jobs = queue
    monkeypatch.setenv("INGEST_JOB_TIMEOUT_S", "0.2")
    settings.cache_clear()
    assert _run_claimed(client, hanging).restart
    job = intake.get_job(jobs[0])
    assert job["state"] == "failed" and "INGEST_JOB_TIMEOUT_S" in job["error"] and "page 165 of 240" in job["error"]
    assert _claim(client) == jobs[1]


@pytest.mark.parametrize("how", ["cancelled", "queued"])
def test_a_cancel_or_a_stop_ends_a_job_that_hangs(queue, hanging, how):
    client, jobs = queue
    act = (lambda j: client.post(f"/api/v1/jobs/{j}/cancel")) if how == "cancelled" else (lambda j: _stop(client, True))
    assert _run_claimed(client, hanging, act).restart
    assert _states(jobs) == [how, "queued"]
