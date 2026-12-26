"""Entity & Timeline Queue and Admin Night Window (lancy.entity_queue, ADR 0005).

Offline: runs against a fresh Turso app_db and a stub AsyncOpenSearch client.
Covers night-window boundary math (crossing midnight & same-day), `all` vs.
`summarize_only` modes, pause/resume, manual 'Run now' drain, job deduplication,
automatic queuing from entity & ERP-event pushes, retroactive `link_entity`
execution, cancel, recovery on restart, and admin endpoints.
"""

import asyncio
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from lancy import api, auth, entities, entity_queue, tokens

PASSWORD = "correct horse battery"


@pytest.fixture
def client(app_db):
    return TestClient(api.app)


def _login(client: TestClient, username: str) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    assert r.status_code == 200, r.text
    client.cookies.clear()
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture
def env(client: TestClient):
    auth.create_local_user("admin", PASSWORD, "Admin", [], is_admin=True)
    admin = _login(client, "admin")
    client.put("/api/v1/admin/kbs/a", json={"title": "A"}, headers=admin)
    client.put("/api/v1/admin/kbs/a/groups", json={"groups": ["qm"]}, headers=admin)
    client.post(
        "/api/v1/admin/users",
        json={"username": "anna", "password": PASSWORD, "groups": ["qm"]},
        headers=admin,
    )
    anna = _login(client, "anna")
    _, write_tok = tokens.create("sync", True, [], ["entities:write", "entities:read"], None)
    return {"admin": admin, "anna": anna, "write": {"Authorization": f"Bearer {write_tok}"}}


def test_night_window_boundaries_and_modes():
    # Overnight window 22:00..06:00 UTC
    nw_all = entity_queue.NightWindow(enabled=True, start="22:00", end="06:00", timezone="UTC", mode="all")
    daytime = datetime(2026, 12, 26, 14, 0, tzinfo=UTC)
    late_night = datetime(2026, 12, 26, 23, 30, tzinfo=UTC)
    early_morning = datetime(2026, 12, 27, 5, 59, tzinfo=UTC)
    end_edge = datetime(2026, 12, 27, 6, 0, tzinfo=UTC)

    assert not entity_queue.in_window(nw_all, daytime)
    assert entity_queue.in_window(nw_all, late_night)
    assert entity_queue.in_window(nw_all, early_morning)
    assert not entity_queue.in_window(nw_all, end_edge)
    assert entity_queue.next_window_start(nw_all, daytime) == "2026-12-26T22:00:00.000+00:00"
    assert entity_queue.next_window_start(nw_all, late_night) is None

    # Daytime permissions by mode:
    assert entity_queue.allowed_kinds(nw_all, False, daytime) == frozenset()
    assert entity_queue.allowed_kinds(nw_all, True, daytime) == entity_queue.ALL_KINDS
    assert entity_queue.allowed_kinds(nw_all, False, late_night) == entity_queue.ALL_KINDS

    nw_sum = nw_all.model_copy(update={"mode": "summarize_only"})
    assert entity_queue.allowed_kinds(nw_sum, False, daytime) == entity_queue.LINK_KINDS
    assert entity_queue.allowed_kinds(nw_sum, False, late_night) == entity_queue.ALL_KINDS

    # Disabled window allows everything anytime.
    nw_off = nw_all.model_copy(update={"enabled": False})
    assert entity_queue.in_window(nw_off, daytime) is True
    assert entity_queue.allowed_kinds(nw_off, False, daytime) == entity_queue.ALL_KINDS

    # Same-day window 01:00..05:00 UTC.
    nw_same = entity_queue.NightWindow(enabled=True, start="01:00", end="05:00", timezone="UTC", mode="all")
    assert entity_queue.in_window(nw_same, datetime(2026, 12, 26, 3, 0, tzinfo=UTC))
    assert not entity_queue.in_window(nw_same, datetime(2026, 12, 26, 6, 0, tzinfo=UTC))

    # Validation rejects identical start/end and unknown timezones.
    with pytest.raises(ValueError):
        entity_queue.NightWindow(start="22:00", end="22:00")
    with pytest.raises(ValueError):
        entity_queue.NightWindow(timezone="Mars/Olympus")


class _StubOS:
    """Stub AsyncOpenSearch returning one matching doc for retroactive linking."""

    def __init__(self):
        self.bulk_calls: list[list[dict[str, Any]]] = []

    async def search(self, index: str, body: dict[str, Any], **_kw):
        if body.get("size") == 0 and "aggs" in body:
            return {
                "aggregations": {
                    "kbs": {"buckets": [{"key": "a", "docs": {"buckets": [{"key": "DOC-1/1/1/Note.md"}]}}]}
                }
            }
        return {
            "hits": {
                "hits": [
                    {
                        "_id": "c1",
                        "_source": {
                            "doc": "DOC-1/1/1/Note.md",
                            "doc_id": "DOC-1",
                            "title": "Project M47119 Notes",
                            "chunk_index": 0,
                            "part": "",
                            "document_released_at": "2025-10-01",
                            "content": "Status update for M47119.",
                        },
                    }
                ]
            }
        }

    async def bulk(self, body: list[dict[str, Any]], **_kw):
        self.bulk_calls.append(body)
        return {"errors": False, "items": []}


def test_push_enqueues_retroactive_link_and_respects_night_window(client: TestClient, env):
    # Register type and push entity -> automatically queues one link_entity job.
    client.put("/api/v1/entity-types/project", json={"label": "Project", "description": "P"}, headers=env["write"])
    r = client.put("/api/v1/entities/project/M47119", json={"label": "Valve Housing"}, headers=env["write"])
    assert r.status_code == 201
    # Pushing an identical entity again is unchanged and queues no duplicate.
    client.put("/api/v1/entities/project/M47119", json={"label": "Valve Housing"}, headers=env["write"])

    # Push an ERP event with references -> deduplicates against the already-queued link_entity job.
    client.post(
        "/api/v1/entity-events/bulk",
        json={
            "items": [
                {
                    "external_id": "SO-1",
                    "event_date": "2025-03-10",
                    "summary": "Order",
                    "entities": [{"type": "project", "key": "M47119"}],
                    "references": ["SO-1"],
                }
            ]
        },
        headers=env["write"],
    )

    ov = client.get("/api/v1/admin/entity-queue", headers=env["admin"]).json()
    assert ov["queued"] == {"total": 1, "linking": 1, "summarizing": 0}
    assert ov["next"][0]["kind"] == "link_entity"
    assert ov["next"][0]["target"]["key"] == "M47119"

    # Non-admins are refused on admin entity queue endpoints.
    assert client.get("/api/v1/admin/entity-queue", headers=env["anna"]).status_code == 403
    assert client.put("/api/v1/admin/night-window", json={"enabled": False}, headers=env["anna"]).status_code == 403

    # Configure night window 22:00..06:00 UTC in mode="all": daytime process_one does nothing.
    r_nw = client.put(
        "/api/v1/admin/night-window",
        json={"enabled": True, "start": "22:00", "end": "06:00", "timezone": "UTC", "mode": "all"},
        headers=env["admin"],
    )
    assert r_nw.status_code == 200
    daytime = datetime(2026, 12, 26, 14, 0, tzinfo=UTC)
    stub_os = _StubOS()
    assert asyncio.run(entity_queue.process_one(stub_os, now_utc=daytime)) is None

    # Admin pauses queue -> Run now is refused with 409 while paused.
    assert client.put("/api/v1/admin/entity-queue/paused", json={"paused": True}, headers=env["admin"]).status_code == 200
    assert client.post("/api/v1/admin/entity-queue/run-now", headers=env["admin"]).status_code == 409
    assert client.put("/api/v1/admin/entity-queue/paused", json={"paused": False}, headers=env["admin"]).status_code == 200

    # Admin clicks "Run now" -> drains the queued link_entity job immediately even during daytime!
    assert client.post("/api/v1/admin/entity-queue/run-now", headers=env["admin"]).status_code == 200
    ran = asyncio.run(entity_queue.process_one(stub_os, now_utc=daytime))
    assert ran is not None and ran["state"] == "done" and ran["stats"] == {
        "candidates": 1,
        "chunks_tagged": 1,
        "summaries_queued": 1,
    }
    # link_entity automatically queued a summarize_doc job for the linked document; drain it too.
    ran_sum = asyncio.run(entity_queue.process_one(stub_os, now_utc=daytime))
    assert ran_sum is not None and ran_sum["kind"] == "summarize_doc" and ran_sum["state"] == "done"
    # Next tick sees empty queue and automatically clears run_now.
    assert asyncio.run(entity_queue.process_one(stub_os, now_utc=daytime)) is None
    assert entity_queue.is_run_now() is False
    assert len(entities.list_entity_documents("a", "project", "M47119")) == 1


def test_summarize_only_mode_cancel_and_recovery(client: TestClient, env):
    entity_queue.set_night_window(
        entity_queue.NightWindow(enabled=True, start="22:00", end="06:00", timezone="UTC", mode="summarize_only")
    )
    sum_id = entity_queue.enqueue("summarize_entity", {"entity_id": 1, "type": "project", "key": "M47119"}, kb="a")
    daytime = datetime(2026, 12, 26, 14, 0, tzinfo=UTC)
    night = datetime(2026, 12, 26, 23, 0, tzinfo=UTC)

    # In summarize_only mode, summarize_entity waits during daytime...
    assert asyncio.run(entity_queue.process_one(_StubOS(), now_utc=daytime)) is None

    # ...and can be cancelled via admin endpoint.
    r_cancel = client.post(f"/api/v1/admin/entity-queue/jobs/{sum_id}/cancel", headers=env["admin"])
    assert r_cancel.status_code == 200 and r_cancel.json()["state"] == "cancelled"

    # Re-queue and test restart recovery + execution inside night window.
    sum_id2 = entity_queue.enqueue("summarize_entity", {"entity_id": 1, "type": "project", "key": "M47119"}, kb="a")
    claimed = entity_queue.claim_next(entity_queue.ALL_KINDS)
    assert claimed is not None and claimed["id"] == sum_id2
    assert entity_queue.recover_interrupted() == 1

    ran = asyncio.run(entity_queue.process_one(_StubOS(), now_utc=night))
    assert ran is not None and ran["id"] == sum_id2 and ran["state"] == "done"

    # Retry failed re-queues failed jobs cleanly.
    bad_id = entity_queue.enqueue("summarize_entity", {"entity_id": 2, "type": "project", "key": "M47205"}, kb="a")
    entity_queue.finish_job(bad_id, "failed", {}, "simulated error")
    r_retry = client.post("/api/v1/admin/entity-queue/retry-failed", headers=env["admin"])
    assert r_retry.status_code == 200 and r_retry.json() == {"requeued": 1}
    ov = client.get("/api/v1/admin/entity-queue", headers=env["admin"]).json()
    assert ov["queued"]["summarizing"] == 1 and ov["next"][0]["id"] == bad_id


def test_night_window_include_intake_and_run_now(client: TestClient, env, monkeypatch, tmp_path):
    import io

    from lancy import intake
    from lancy.config import settings

    monkeypatch.setenv("INTAKE_DIR", str(tmp_path / "intake"))
    settings.cache_clear()
    try:
        intake.push("a", "DOC-NW", "1", "1", "a.md", io.BytesIO(b"hello"), {"title": "Doc"}, False)
        daytime = datetime(2026, 12, 26, 14, 0, tzinfo=UTC)
        night = datetime(2026, 12, 26, 23, 0, tzinfo=UTC)

        # With include_intake=True outside the window, claim_job holds the job.
        r = client.put(
            "/api/v1/admin/night-window",
            json={"enabled": True, "start": "22:00", "end": "06:00", "timezone": "UTC", "mode": "all", "include_intake": True},
            headers=env["admin"],
        )
        assert r.status_code == 200 and r.json()["include_intake"] is True
        assert intake.claim_job(now_utc=daytime) is None

        # Admin clicks Run now on Document intake -> claims immediately during daytime, then auto-clears when drained.
        assert client.post("/api/v1/admin/ingest/run-now", headers=env["admin"]).status_code == 200
        claimed = intake.claim_job(now_utc=daytime)
        assert claimed is not None and claimed["doc_id"] == "DOC-NW"
        assert intake.claim_job(now_utc=daytime) is None
        assert entity_queue.is_intake_run_now() is False

        # Inside the night window, claim_job works normally without Run now.
        intake.push("a", "DOC-NW2", "1", "1", "b.md", io.BytesIO(b"world"), {"title": "Doc 2"}, False)
        claimed2 = intake.claim_job(now_utc=night)
        assert claimed2 is not None and claimed2["doc_id"] == "DOC-NW2"
    finally:
        settings.cache_clear()
