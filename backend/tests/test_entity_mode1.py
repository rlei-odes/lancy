"""Mode 1: `@` mention autocomplete, Entity Timeline API, entity-scoped
conversations and entity-filtered retrieval with citable ERP context (ADR 0005).

Offline: runs against a fresh Turso app_db and mocked LLM/OpenSearch clients.
"""

import io
from typing import Any

import pytest
from fastapi.testclient import TestClient
from haystack import Document
from haystack.dataclasses import ChatMessage

from lancy import api, auth, clients, db, entities, intake
from lancy.config import settings

PASSWORD = "correct horse battery"


@pytest.fixture
def client(app_db, monkeypatch, tmp_path):
    monkeypatch.setenv("INTAKE_DIR", str(tmp_path / "intake"))
    settings.cache_clear()
    try:
        yield TestClient(api.app)
    finally:
        settings.cache_clear()


def _login(client: TestClient, username: str) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    assert r.status_code == 200, r.text
    client.cookies.clear()
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture
def env(client: TestClient):
    auth.create_local_user("admin", PASSWORD, "Admin", [], is_admin=True)
    admin = _login(client, "admin")
    for kb, grp in (("a", "qm"), ("b", "hr")):
        client.put(f"/api/v1/admin/kbs/{kb}", json={"title": kb.upper()}, headers=admin)
        client.put(f"/api/v1/admin/kbs/{kb}/groups", json={"groups": [grp]}, headers=admin)
    client.post(
        "/api/v1/admin/users",
        json={"username": "anna", "password": PASSWORD, "groups": ["qm"]},
        headers=admin,
    )
    anna = _login(client, "anna")

    entities.upsert_type("customer", "Customer", "Customer company")
    entities.upsert_type("project", "Project", "Sold part number")
    entities.upsert_entity("customer", "C-1040", label="Helvetia MedTech AG")
    entities.upsert_entity(
        "project",
        "M47119",
        label="Valve Housing Titanium",
        status="active",
        aliases=[{"alias": "HMT-9920-V2", "kind": "customer_part_no"}],
        attributes={"family": "Valves"},
        relations=[{"rel": "FOR_CUSTOMER", "target_type": "customer", "target_key": "C-1040"}],
    )
    entities.upsert_entity("project", "M47205", label="Sensor Bracket PEEK", status="active")

    # Push documents in KB `a` and KB `b` and link them.
    intake.push(
        "a", "SPEC-1", "A", "1", "Spec_M47119.md", io.BytesIO(b"spec"),
        {"title": "Valve Housing Spec", "document_released_at": "2024-03-01", "document_type": "Spec"}, False,
    )
    intake.push(
        "a", "MM-1", "1", "1", "Weekly.md", io.BytesIO(b"weekly"),
        {"title": "Weekly Meeting", "document_released_at": "2025-07-10", "document_type": "Minutes"}, False,
    )
    intake.push(
        "b", "HR-1", "1", "1", "Secret.md", io.BytesIO(b"secret"),
        {"title": "HR Secret", "document_released_at": "2025-09-01"}, False,
    )

    m47119 = entities.get_entity("project", "M47119")
    assert m47119 is not None
    eid = m47119["id"]
    spec_doc = intake.doc_path("SPEC-1", "A", "1", "Spec_M47119.md")
    mm_doc = intake.doc_path("MM-1", "1", "1", "Weekly.md")
    hr_doc = intake.doc_path("HR-1", "1", "1", "Secret.md")
    db.run(
        lambda con: (
            con.execute(
                "INSERT INTO entity_document VALUES ('a', ?, 'SPEC-1', ?, 'subject', 'metadata', 1.0, 2, 1.0, '2024-03-01', '2024-03-01T00:00:00Z')",
                (spec_doc, eid),
            ),
            con.execute(
                "INSERT INTO entity_document VALUES ('a', ?, 'MM-1', ?, 'mention', 'text', 0.55, 1, 0.25, '2025-07-10', '2025-07-10T00:00:00Z')",
                (mm_doc, eid),
            ),
            con.execute(
                "INSERT INTO entity_document VALUES ('b', ?, 'HR-1', ?, 'subject', 'metadata', 1.0, 1, 1.0, '2025-09-01', '2025-09-01T00:00:00Z')",
                (hr_doc, eid),
            ),
            con.execute(
                "INSERT INTO entity_brief VALUES ('a', ?, 'KB A summary of M47119.', '[]', 'wm1', 'qwen4', '2026-01-01T00:00:00Z')",
                (eid,),
            ),
            con.execute(
                "INSERT INTO entity_brief VALUES ('b', ?, 'SECRET HR BRIEF.', '[]', 'wm2', 'qwen4', '2026-01-01T00:00:00Z')",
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
            "entities": [{"type": "project", "key": "M47119"}, {"type": "customer", "key": "C-1040"}],
            "references": [{"ref": "SO-2025-88412", "ref_type": "sales_order"}],
        },
        {
            "external_id": "EV-B-ONLY",
            "kb": "b",
            "event_date": "2025-11-01",
            "category": "note",
            "summary": "Restricted KB b event",
            "entities": [{"type": "project", "key": "M47119"}],
        },
    ])
    return {"admin": admin, "anna": anna}


def test_suggest_and_timeline_with_kb_isolation(client: TestClient, env):
    # Empty query returns entities ranked by activity in KB `a` (M47119 first).
    r0 = client.get("/api/v1/kbs/a/entities/suggest?q=", headers=env["anna"])
    assert r0.status_code == 200
    items = r0.json()
    assert items[0]["key"] == "M47119" and items[0]["documents"] == 2 and items[0]["events"] == 1

    # Alias lookup finds M47119 and reports matched_alias.
    r_alias = client.get("/api/v1/kbs/a/entities/suggest?q=HMT-9920", headers=env["anna"])
    assert r_alias.status_code == 200
    assert r_alias.json()[0]["key"] == "M47119"
    assert r_alias.json()[0]["matched_alias"] == "HMT-9920-V2"

    # Restricted KB returns 404.
    assert client.get("/api/v1/kbs/b/entities/suggest?q=M47", headers=env["anna"]).status_code == 404
    assert client.get("/api/v1/kbs/b/entities/project/M47119/timeline", headers=env["anna"]).status_code == 404

    # Timeline in KB `a` shows KB `a` docs, KB `a` brief, and global ERP event — NEVER KB `b` data!
    tl = client.get("/api/v1/kbs/a/entities/project/M47119/timeline?include_mentions=true", headers=env["anna"]).json()
    assert tl["brief"]["summary"] == "KB A summary of M47119."
    assert tl["counts"]["documents_subject"] == 1 and tl["counts"]["documents_mention"] == 1
    assert [d["doc_id"] for d in tl["documents"]] == ["MM-1", "SPEC-1"]
    assert [e["external_id"] for e in tl["events"]] == ["SO-2025-88412"]

    # include_mentions=false keeps only subject documents.
    tl_subj = client.get("/api/v1/kbs/a/entities/project/M47119/timeline?include_mentions=false", headers=env["anna"]).json()
    assert [d["doc_id"] for d in tl_subj["documents"]] == ["SPEC-1"]


def test_conversation_entity_scope_validation_and_persistence(client: TestClient, env):
    # Unknown entity rejected with 422.
    bad = client.post(
        "/api/v1/conversations",
        json={"kb": "a", "entities": [{"type": "project", "key": "DOES-NOT-EXIST"}]},
        headers=env["anna"],
    )
    assert bad.status_code == 422

    # Creating conversation with entity scope persists enriched labels and include_entity_mentions.
    created = client.post(
        "/api/v1/conversations",
        json={
            "kb": "a",
            "entities": [{"type": "project", "key": "M47119"}, {"type": "project", "key": "M47205"}],
            "include_entity_mentions": True,
        },
        headers=env["anna"],
    )
    assert created.status_code == 201, created.text
    c = created.json()
    assert [e["key"] for e in c["entities"]] == ["M47119", "M47205"]
    assert c["entities"][0]["label"] == "Valve Housing Titanium"
    assert c["include_entity_mentions"] is True

    fetched = client.get(f"/api/v1/conversations/{c['id']}", headers=env["anna"]).json()
    assert [e["key"] for e in fetched["entities"]] == ["M47119", "M47205"]
    assert fetched["include_entity_mentions"] is True


def test_entity_filter_clause_and_scoped_answer_includes_citable_erp_context(client: TestClient, env, monkeypatch):
    # Verify OpenSearch filter clause shapes.
    assert entities.filter_clause([{"type": "project", "key": "M47119"}], False) == {
        "terms": {"entities_subject": ["project:M47119"]}
    }
    clause_with_mentions = entities.filter_clause([{"type": "project", "key": "M47119"}], True)
    assert clause_with_mentions["bool"]["should"] == [
        {"terms": {"entities_subject": ["project:M47119"]}},
        {"terms": {"entities_mention": ["project:M47119"]}},
    ]

    # End-to-end mocked /api/v1/answer with entity scope: verify OpenSearch receives
    # the entity filter AND the ERP event context enters sources as a citable handle.
    captured_os: dict[str, Any] = {}

    class _FakeEmbedder:
        async def run_async(self, text: str):
            return {"embedding": [0.1] * 4}

    class _FakeOS:
        async def search(self, index: str, body: dict[str, Any], params: dict[str, Any] | None = None):
            captured_os["body"] = body
            return {
                "hits": {
                    "hits": [
                        {
                            "_id": "chunk-spec-1",
                            "_score": 0.9,
                            "matched_queries": ["keyword", "vector"],
                            "_source": {
                                "doc": "SPEC-1/A/1/Spec_M47119.md",
                                "doc_title": "Valve Housing Spec",
                                "doc_id": "SPEC-1",
                                "content": "Material: Titanium Grade 5 for M47119.",
                            },
                        }
                    ]
                }
            }

    class _FakeRanker:
        async def rerank(self, query: str, docs: list[Document], top_k: int, instruction: str):
            return docs[:top_k]

    class _FakeLLM:
        async def run_async(self, messages, generation_kwargs=None):
            reply = (
                '{"status": "answered", "claims": ['
                '{"layout": "sentence", "text": "200 pcs of **M47119** were sold to Helvetia MedTech AG.", '
                '"citations": [{"source": "S2", "quote": "200 pcs of M47119 sold to Helvetia MedTech AG"}]}'
                '], "missing": ""}'
            )
            return {"replies": [ChatMessage.from_assistant(reply, meta={"finish_reason": "stop"})]}

    monkeypatch.setattr(clients, "embedder", _FakeEmbedder())
    monkeypatch.setattr(clients, "os_client", _FakeOS())
    monkeypatch.setattr(clients, "ranker", _FakeRanker())
    monkeypatch.setattr(clients, "llm", _FakeLLM())

    resp = client.post(
        "/api/v1/answer",
        json={
            "kb": "a",
            "question": "How many pieces of M47119 were sold?",
            "entities": [{"type": "project", "key": "M47119"}],
        },
        headers=env["anna"],
    )
    assert resp.status_code == 200, resp.text
    ans = resp.json()
    # Both BM25 and k-NN sub-queries received the entity filter clause!
    kw_filter = captured_os["body"]["query"]["hybrid"]["queries"][0]["bool"]["filter"][0]["bool"]["filter"]
    knn_filter = captured_os["body"]["query"]["hybrid"]["queries"][1]["knn"]["embedding"]["filter"]["bool"]["filter"]
    expected_clause = {"terms": {"entities_subject": ["project:M47119"]}}
    assert expected_clause in kw_filter and expected_clause in knn_filter

    # S2 is the citable ERP/master-data source and quote verification passed!
    assert [s["doc"] for s in ans["sources"]] == ["SPEC-1/A/1/Spec_M47119.md", "entity:project:M47119"]
    assert ans["claims"][0]["citations"][0]["source"] == "S2"
    assert ans["claims"][0]["citations"][0]["quote_found"] is True
    # KB `b` secret brief must never appear in KB `a`'s entity source.
    assert "SECRET HR BRIEF" not in ans["sources"][1]["text"]
    assert "KB A summary of M47119." in ans["sources"][1]["text"]


def test_context_documents_keeps_old_erp_events_past_doc_event_limit(env):
    """High-volume extracted document events must never truncate older ERP events."""
    m47119 = entities.get_entity("project", "M47119")
    assert m47119 is not None
    eid = m47119["id"]
    entities.bulk_upsert_erp_events([
        {
            "external_id": "SO-2023-OLDEST",
            "event_date": "2023-01-15",
            "category": "sales_order",
            "summary": "Pilot order 50 pcs M47119",
            "entities": [{"type": "project", "key": "M47119"}],
            "references": [{"ref": "SO-2023-OLDEST", "ref_type": "sales_order"}],
        }
    ])

    def insert_many(con):
        for i in range(110):
            con.execute(
                """INSERT INTO entity_event
                     (origin, external_id, kb, doc, chunk_id, event_date, date_source, category,
                      summary, status, attributes, source_hash, created_at, updated_at)
                   VALUES ('document', NULL, 'a', 'SPEC-1/A/1/Spec_M47119.md', ?, '2025-12-01',
                           'event', 'note', ?, NULL, '{}', 'h', '2025-12-01T00:00:00Z', '2025-12-01T00:00:00Z')""",
                (f"ch-{i}", f"Doc event {i}"),
            )
            ev_id = con.execute("SELECT last_insert_rowid()").fetchone()[0]
            con.execute("INSERT INTO entity_event_entity VALUES (?, ?)", (ev_id, eid))

    db.run(insert_many)
    docs = entities.context_documents("a", [{"type": "project", "key": "M47119"}])
    assert len(docs) == 1
    assert "SO-2023-OLDEST" in docs[0].content
    assert "Pilot order 50 pcs M47119" in docs[0].content
    # The suggestions count ERP events, not the facts extracted from documents.
    assert [s["events"] for s in entities.suggest("a", "M47119")] == [
        len(entities.list_events("project", "M47119", "erp", "a"))]


def test_agent_and_answer_receive_entity_scope_and_seeded_erp_context(client: TestClient, env, monkeypatch):
    """When agent=True with an @-entity scope, the agent sees entity_docs on turn 1
    and both agent and answer prompts include the explicit Active master-data scope line."""
    from haystack.dataclasses import ToolCall

    seen_prompts: list[str] = []

    class _FakeEmbedder:
        async def run_async(self, text: str):
            return {"embedding": [0.1] * 4}

    class _FakeOS:
        async def search(self, index: str, body: dict[str, Any], params: dict[str, Any] | None = None):
            return {"hits": {"hits": []}}

    class _FakeRanker:
        async def rerank(self, query: str, docs: list[Document], top_k: int, instruction: str):
            return docs[:top_k]

    class _FakeLLM:
        def run(self, messages, tools=None, generation_kwargs=None, streaming_callback=None):
            raise NotImplementedError

        async def run_async(self, messages, tools=None, generation_kwargs=None, streaming_callback=None):
            seen_prompts.append(messages[-1].text or "")
            if generation_kwargs and generation_kwargs.get("tool_choice") == "required":
                # Agent immediately sees ERP event in seeded source and calls done with 0 extra searches!
                tc = ToolCall(tool_name="done", arguments={"parts": [{"part": "qty", "source": "S1"}]})
                return {"replies": [ChatMessage.from_assistant(tool_calls=[tc], meta={"finish_reason": "tool_calls"})]}
            reply = (
                '{"status": "answered", "claims": ['
                '{"layout": "sentence", "text": "200 pcs of **M47119** were sold.", '
                '"citations": [{"source": "S1", "quote": "200 pcs of M47119 sold to Helvetia MedTech AG"}]}'
                '], "missing": ""}'
            )
            return {"replies": [ChatMessage.from_assistant(reply, meta={"finish_reason": "stop"})]}

    monkeypatch.setattr(clients, "embedder", _FakeEmbedder())
    monkeypatch.setattr(clients, "os_client", _FakeOS())
    monkeypatch.setattr(clients, "ranker", _FakeRanker())
    monkeypatch.setattr(clients, "llm", _FakeLLM())

    resp = client.post(
        "/api/v1/answer",
        json={
            "kb": "a",
            "question": "How many of this did we sell?",
            "agent": True,
            "entities": [{"type": "project", "key": "M47119"}],
        },
        headers=env["anna"],
    )
    assert resp.status_code == 200, resp.text
    ans = resp.json()
    assert ans["status"] == "answered"
    assert len(ans["steps"]) == 1  # 0 extra agent searches needed!
    assert len(seen_prompts) == 2
    # Both agent prompt and answer prompt received the scope header AND the ERP context source!
    assert "Active master-data scope: Project M47119 — Valve Housing Titanium." in seen_prompts[0]
    assert "SO-2025-88412" in seen_prompts[0]
    assert "Active master-data scope: Project M47119 — Valve Housing Titanium." in seen_prompts[1]
