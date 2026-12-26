"""Overnight LLM timeline event extraction and per-KB context briefs
(lancy.entity_summary, ADR 0005 Step 5).

Offline: runs against a fresh Turso app_db with mocked OpenSearch and vLLM
structured-output responses. Verifies handle mapping, idempotency via
source_hash/source_watermark, per-KB brief isolation, queue handoff and admin
KB summary queuing.
"""

import asyncio
import json
from datetime import UTC, date, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from haystack.dataclasses import ChatMessage

from lancy import api, auth, clients, db, entities, entity_queue, entity_summary

PASSWORD = "correct horse battery"


@pytest.fixture
def env(app_db):
    client = TestClient(api.app)
    auth.create_local_user("admin", PASSWORD, "Admin", [], is_admin=True)
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": PASSWORD})
    admin = {"Authorization": f"Bearer {r.json()['token']}"}
    for kb in ("a", "b"):
        client.put(f"/api/v1/admin/kbs/{kb}", json={"title": kb.upper()}, headers=admin)
    entities.upsert_type("customer", "Customer", "Customer company")
    entities.upsert_type("project", "Project", "Sold part number")
    entities.upsert_entity("customer", "C-1040", label="Helvetia MedTech AG")
    entities.upsert_entity(
        "project",
        "M47119",
        label="Valve Housing Titanium",
        status="active",
        relations=[{"rel": "FOR_CUSTOMER", "target_type": "customer", "target_key": "C-1040"}],
    )
    m47119 = entities.get_entity("project", "M47119")
    assert m47119 is not None
    eid = m47119["id"]
    db.run(
        lambda con: (
            con.execute(
                "INSERT INTO entity_document VALUES ('a', '8D-1/1/1/8D_M47119.md', '8D-1', ?, 'subject', 'title', 0.95, 2, 1.0, '2025-08-20', '2025-08-20T00:00:00Z')",
                (eid,),
            ),
            con.execute(
                "INSERT INTO entity_chunk VALUES ('a', '8D-1/1/1/8D_M47119.md', 'chunk-8d-1', ?, 'subject', 'text', 0.95, '2025-08-20')",
                (eid,),
            ),
            con.execute(
                "INSERT INTO entity_document VALUES ('b', 'SEC-1/1/1/Secret.md', 'SEC-1', ?, 'subject', 'metadata', 1.0, 1, 1.0, '2025-09-01', '2025-09-01T00:00:00Z')",
                (eid,),
            ),
        )
    )
    entities.bulk_upsert_erp_events([
        {
            "external_id": "SO-2025-88412",
            "event_date": "2025-03-10",
            "category": "sales_order",
            "summary": "200 pcs of M47119 sold to Helvetia MedTech AG",
            "entities": [{"type": "project", "key": "M47119"}],
            "references": [{"ref": "SO-2025-88412", "ref_type": "sales_order"}],
        },
        {
            "external_id": "EV-B-SECRET",
            "kb": "b",
            "event_date": "2025-10-01",
            "category": "note",
            "summary": "CONFIDENTIAL KB B MARGIN NOTE",
            "entities": [{"type": "project", "key": "M47119"}],
        },
    ])
    return {"client": client, "admin": admin, "entity_id": eid}


class _FakeOS:
    async def search(self, index: str, body: dict[str, Any], **_kw):
        return {
            "hits": {
                "hits": [
                    {
                        "_id": "chunk-8d-0",
                        "_source": {
                            "title": "8D Report Coating Flaking M47119",
                            "document_type": "8D-Bericht",
                            "document_released_at": "2025-08-20",
                            "chunk_index": 0,
                            "part": "",
                            "content": "8D report opened 2025-08-12 for M47119 coating flaking on batch B-2025-041.",
                        },
                    },
                    {
                        "_id": "chunk-8d-1",
                        "_source": {
                            "title": "8D Report Coating Flaking M47119",
                            "document_type": "8D-Bericht",
                            "document_released_at": "2025-08-20",
                            "chunk_index": 1,
                            "part": "",
                            "content": "Corrective action: ultrasonic cleaning bath temperature raised to 65 C on 2025-08-18.",
                        },
                    },
                ]
            }
        }


def test_summarize_document_and_entity_brief_idempotency_and_kb_isolation(env, monkeypatch):
    calls: list[dict[str, Any]] = []

    class _FakeLLM:
        async def run_async(self, messages, generation_kwargs=None):
            schema_name = generation_kwargs["response_format"]["json_schema"]["name"]
            calls.append({"schema": schema_name, "system": messages[0].text, "user": messages[1].text})
            if schema_name == "extract_entity_events":
                reply = json.dumps({
                    "events": [
                        {
                            "entity": "project:M47119",
                            "event_date": "2025-08-12",
                            "category": "issue",
                            "summary": "Coating flaking reported on M47119 batch B-2025-041.",
                            "status": "open",
                            "chunk": "C1",
                        },
                        {
                            "entity": "project:M47119",
                            "event_date": "2025-08-18",
                            "category": "change",
                            "summary": "Ultrasonic cleaning bath temperature raised to 65 C as corrective action.",
                            "status": "closed",
                            "chunk": "C2",
                        },
                    ]
                })
            else:
                reply = json.dumps({
                    "overview": "M47119 (Valve Housing Titanium) is supplied to Helvetia MedTech AG.",
                    "milestones": [
                        "**2025-03-10**: 200 pcs sold under **SO-2025-88412** [C1].",
                        "**2025-08-18**: Coating flaking on batch **B-2025-041** resolved by raising ultrasonic bath to **65 C** [C2].",
                    ],
                    "current_status": "Corrective action closed; production running normally.",
                    "cited_chunks": ["C1", "C2"],
                })
            return {"replies": [ChatMessage.from_assistant(reply, meta={"finish_reason": "stop"})]}

    monkeypatch.setattr(clients, "llm", _FakeLLM())
    os_client = _FakeOS()

    # 1. Extract document events -> saves 2 events mapped to real chunk IDs and queues summarize_entity.
    res1 = asyncio.run(entity_summary.summarize_document(os_client, "a", "8D-1/1/1/8D_M47119.md"))
    assert res1 == {"events_saved": 2, "entities": 1}
    doc_events = entities.list_events("project", "M47119", origin="document", kb="a")
    assert len(doc_events) == 2
    assert {e["chunk_id"] for e in doc_events} == {"chunk-8d-0", "chunk-8d-1"}

    # Idempotent repeat skips the LLM call completely.
    res1_again = asyncio.run(entity_summary.summarize_document(os_client, "a", "8D-1/1/1/8D_M47119.md"))
    assert res1_again == {"unchanged": True, "entities": 1}
    assert len(calls) == 1

    # 2. Run queued summarize_entity through entity_queue with registered handler.
    entity_queue.register_summarizer(entity_summary.handle_job)
    entity_queue.set_night_window(entity_queue.NightWindow(enabled=False))
    try:
        ran = asyncio.run(entity_queue.process_one(os_client, now_utc=datetime(2026, 12, 26, 23, 0, tzinfo=UTC)))
    finally:
        entity_queue._summarizer = None

    assert ran is not None and ran["kind"] == "summarize_entity" and ran["state"] == "done"
    assert ran["stats"]["citations"] == 2
    assert len(calls) == 2
    # KB `b` secret event and doc must NEVER enter KB `a`'s prompt!
    assert "CONFIDENTIAL KB B MARGIN NOTE" not in calls[1]["user"]
    assert "Secret.md" not in calls[1]["user"]
    assert "SO-2025-88412" in calls[1]["user"]

    # Brief appears in KB `a`'s timeline as clean multi-block Markdown (handles stripped), NOT in KB `b`.
    tl_a = entities.timeline("a", "project", "M47119")
    tl_b = entities.timeline("b", "project", "M47119")
    assert tl_a["brief"] is not None
    assert "65 C" in tl_a["brief"]["summary"]
    assert "\n\n- **2025-03-10**:" in tl_a["brief"]["summary"]
    assert "[C1]" not in tl_a["brief"]["summary"] and "[C2]" not in tl_a["brief"]["summary"]
    assert "this object FOR_CUSTOMER customer:C-1040" in calls[1]["user"]
    assert set(tl_a["brief"]["citations"]) == {"chunk-8d-0", "chunk-8d-1"}
    assert tl_b["brief"] is None

    # Second summarize_entity call is unchanged (0 extra LLM calls).
    res2_again = asyncio.run(entity_summary.summarize_entity("a", "project", "M47119"))
    assert res2_again == {"unchanged": True}
    assert len(calls) == 2

    # Changing brief_language invalidates watermark and passes the chosen language rule to the LLM.
    r_lang = env["client"].put(
        "/api/v1/admin/night-window",
        json={
            "enabled": False,
            "start": "22:00",
            "end": "06:00",
            "timezone": "Europe/Zurich",
            "mode": "all",
            "include_intake": False,
            "brief_language": "de",
        },
        headers=env["admin"],
    )
    assert r_lang.status_code == 200
    assert r_lang.json()["brief_language"] == "de"

    res2_de = asyncio.run(entity_summary.summarize_entity("a", "project", "M47119"))
    assert "unchanged" not in res2_de
    assert len(calls) == 3
    assert "German (Swiss spelling: use ss, never ß)" in calls[2]["system"]
    assert "`milestones`" in calls[2]["system"]
    tl_a_de = entities.timeline("a", "project", "M47119")
    assert "**Aktueller Stand:**" in tl_a_de["brief"]["summary"]
    today_iso = date.today().isoformat()
    assert f"Today's date: {today_iso}" in calls[0]["user"]
    assert f"Today's date: {today_iso}." in calls[2]["user"]

    # 3. Admin endpoint queues all linked docs & entities in KB `a`.
    r_q = env["client"].post("/api/v1/admin/kbs/a/entities/summarize", headers=env["admin"])
    assert r_q.status_code == 200
    assert r_q.json() == {"kb": "a", "documents_queued": 1, "entities_queued": 1}
