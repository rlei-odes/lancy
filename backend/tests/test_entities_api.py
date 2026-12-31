"""Master-data entity graph and ERP events Push API (lancy.entities, ADR 0005).

Offline: runs against a fresh Turso app_db via FastAPI TestClient, with no
OpenSearch or vLLM calls. Covers entity types, single/bulk/snapshot entity
upserts, aliases and inferred match modes, multi-hop relations, ERP events with
transaction references, explicit KB document links, cursor pagination, token
scopes and KB access boundaries.
"""

import io

import pytest
from fastapi.testclient import TestClient

from lancy import api, auth, entities, intake, tokens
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
    """Admin, two KBs (`a` readable by Anna, `b` by HR only), a regular user,
    and API tokens with entity scopes."""
    auth.create_local_user("admin", PASSWORD, "Admin", [], is_admin=True)
    admin = _login(client, "admin")
    for kb, grp in (("a", "qm"), ("b", "hr")):
        assert client.put(f"/api/v1/admin/kbs/{kb}", json={"title": kb.upper()}, headers=admin).status_code == 200
        assert client.put(f"/api/v1/admin/kbs/{kb}/groups", json={"groups": [grp]}, headers=admin).status_code == 200
    r = client.post(
        "/api/v1/admin/users",
        json={"username": "anna", "password": PASSWORD, "groups": ["qm"]},
        headers=admin,
    )
    assert r.status_code == 201
    anna = _login(client, "anna")

    _, write_tok = tokens.create("erp-sync", False, ["a"], ["entities:write", "entities:read"], None)
    _, read_tok = tokens.create("erp-reader", False, ["a"], ["entities:read"], None)
    _, wrong_scope_tok = tokens.create("doc-only", False, ["a"], ["documents:read"], None)
    return {
        "admin": admin,
        "anna": anna,
        "write": {"Authorization": f"Bearer {write_tok}"},
        "read": {"Authorization": f"Bearer {read_tok}"},
        "wrong": {"Authorization": f"Bearer {wrong_scope_tok}"},
    }


def test_norm_and_infer_match_mode():
    assert entities.norm("m-47119") == "M47119"
    assert entities.norm("123456_A_003") == "123456A003"
    assert entities.infer_match_mode("M47119") == "any"
    assert entities.infer_match_mode("123456_A_003") == "any"
    assert entities.infer_match_mode("HMT-9920-V2") == "any"
    assert entities.infer_match_mode("SO-2025-88412") == "any"
    # Bare short numbers require context or metadata to avoid false matches.
    assert entities.infer_match_mode("47119") == "metadata_or_context"
    assert entities.infer_match_mode("123456") == "metadata_or_context"
    # Long numeric codes (7+ digits) are distinctive enough.
    assert entities.infer_match_mode("1234567") == "any"
    # 1-2 character codes never match free text.
    assert entities.infer_match_mode("A1") == "metadata_only"


def test_entity_types_and_auth(client: TestClient, env):
    # Regular users and tokens without entities:write are refused.
    body = {
        "label": "Project",
        "description": "Customer project / sold part number",
        "key_pattern": r"\bM\d{5}\b",
        "context_words": ["Projekt", "Project", "Art."],
        "metadata_fields": ["extra.project_id"],
    }
    assert client.put("/api/v1/entity-types/project", json=body, headers=env["anna"]).status_code == 403
    assert client.put("/api/v1/entity-types/project", json=body, headers=env["read"]).status_code == 403
    assert client.put("/api/v1/entity-types/project", json=body, headers=env["wrong"]).status_code == 403
    assert client.put("/api/v1/entity-types/project", json=body).status_code == 401

    # Invalid regex and invalid type slug are refused with 422.
    assert client.put("/api/v1/entity-types/BAD_TYPE", json=body, headers=env["write"]).status_code == 422
    assert (
        client.put("/api/v1/entity-types/project", json={**body, "key_pattern": "[unclosed"}, headers=env["write"]).status_code
        == 422
    )

    r = client.put("/api/v1/entity-types/project", json=body, headers=env["write"])
    assert r.status_code == 200
    data = r.json()
    assert data["type"] == "project"
    assert data["context_words"] == ["Projekt", "Project", "Art."]
    assert data["metadata_fields"] == ["extra.project_id"]

    # Both users and entities:read tokens can list types; wrong-scope tokens cannot.
    assert len(client.get("/api/v1/entity-types", headers=env["anna"]).json()) == 1
    assert len(client.get("/api/v1/entity-types", headers=env["read"]).json()) == 1
    assert client.get("/api/v1/entity-types", headers=env["wrong"]).status_code == 403


def test_single_entity_upsert_idempotency_aliases_and_relations(client: TestClient, env):
    for t, label in (("customer", "Customer"), ("project", "Project")):
        assert (
            client.put(
                f"/api/v1/entity-types/{t}",
                json={"label": label, "description": label},
                headers=env["write"],
            ).status_code
            == 200
        )

    # Unknown entity type -> 404.
    assert client.put("/api/v1/entities/unknown/X1", json={"label": "X"}, headers=env["write"]).status_code == 404

    r = client.put(
        "/api/v1/entities/customer/C-1040",
        json={"label": "Helvetia MedTech AG", "status": "active"},
        headers=env["write"],
    )
    assert r.status_code == 201 and r.json()["created"] is True

    proj_body = {
        "label": "Valve Housing Titanium",
        "status": "active",
        "aliases": [
            {"alias": "47119", "kind": "short_no"},
            {"alias": "HMT-9920-V2", "kind": "customer_part_no"},
        ],
        "attributes": {"family": "Valves", "rev": "C"},
        "relations": [
            {"rel": "FOR_CUSTOMER", "target_type": "customer", "target_key": "C-1040"},
            {"rel": "DERIVED_FROM", "target_type": "project", "target_key": "M00000"},
        ],
    }
    r1 = client.put("/api/v1/entities/project/M47119", json=proj_body, headers=env["write"])
    assert r1.status_code == 201
    d1 = r1.json()
    assert d1["created"] is True and d1["unchanged"] is False
    assert d1["unresolved_relations"] == [{"rel": "DERIVED_FROM", "target_type": "project", "target_key": "M00000"}]
    aliases = {a["alias"]: a for a in d1["entity"]["aliases"]}
    assert aliases["47119"]["match_mode"] == "metadata_or_context"
    assert aliases["HMT-9920-V2"]["match_mode"] == "any"
    assert d1["entity"]["match_mode"] == "any"

    # Identical second push is idempotent and does not bump updated_at.
    r2 = client.put("/api/v1/entities/project/M47119", json=proj_body, headers=env["write"])
    assert r2.status_code == 200
    assert r2.json()["unchanged"] is True
    assert r2.json()["entity"]["updated_at"] == d1["entity"]["updated_at"]

    # Incoming relation visible on C-1040 and multi-hop related walk works.
    cust = client.get("/api/v1/entities/customer/C-1040", headers=env["anna"]).json()
    assert any(rel["direction"] == "in" and rel["target_key"] == "M47119" for rel in cust["relations"])
    walk = client.get("/api/v1/entities/project/M47119/related?max_hops=2", headers=env["anna"]).json()
    assert walk["truncated"] is False
    assert [e["key"] for e in walk["entities"]] == ["C-1040"]

    # Soft-deactivate keeps the entity retrievable as inactive.
    assert client.delete("/api/v1/entities/project/M47119", headers=env["write"]).status_code == 200
    assert client.get("/api/v1/entities/project/M47119", headers=env["read"]).json()["active"] is False


def test_bulk_upsert_snapshot_drop_guard_and_pagination(client: TestClient, env):
    assert (
        client.put(
            "/api/v1/entity-types/project",
            json={"label": "Project", "description": "Sold part"},
            headers=env["write"],
        ).status_code
        == 200
    )

    items = [
        {
            "key": "M47205",
            "label": "Sensor Bracket",
            # Intra-batch relation referencing M47119 which appears later in the list.
            "relations": [{"rel": "DERIVED_FROM", "target_type": "project", "target_key": "M47119"}],
        },
        {"key": "M47119", "label": "Valve Housing"},
        {"key": "123456_A_003", "label": "Linear Actuator Shaft"},
        {"key": "M48010", "label": "Gearbox Flange"},
        {"key": "M49001", "label": "Prototype Manifold"},
    ]
    r = client.post("/api/v1/entities/project/bulk", json={"mode": "snapshot", "items": items}, headers=env["write"])
    assert r.status_code == 200
    assert r.json() == {
        "type": "project",
        "mode": "snapshot",
        "created": 5,
        "updated": 0,
        "unchanged": 0,
        "deactivated": 0,
        "unresolved_relations": [],
    }

    # Repeat snapshot is completely unchanged.
    r_same = client.post(
        "/api/v1/entities/project/bulk", json={"mode": "snapshot", "items": items}, headers=env["write"]
    )
    assert r_same.json()["unchanged"] == 5 and r_same.json()["deactivated"] == 0

    # Snapshot dropping 4 of 5 active items (80% drop > 20% guard) aborts with 409 and leaves all 5 active.
    r_abort = client.post(
        "/api/v1/entities/project/bulk",
        json={"mode": "snapshot", "max_drop_percent": 20, "items": [items[0]]},
        headers=env["write"],
    )
    assert r_abort.status_code == 409
    assert len(client.get("/api/v1/entities/project?active=true", headers=env["read"]).json()) == 5

    # Snapshot dropping 1 of 5 (20% drop <= 20% guard) deactivates M49001 cleanly.
    r_ok = client.post(
        "/api/v1/entities/project/bulk",
        json={"mode": "snapshot", "max_drop_percent": 20, "items": items[:4]},
        headers=env["write"],
    )
    assert r_ok.status_code == 200 and r_ok.json()["deactivated"] == 1
    assert len(client.get("/api/v1/entities/project?active=true", headers=env["read"]).json()) == 4
    assert [e["key"] for e in client.get("/api/v1/entities/project?active=false", headers=env["read"]).json()] == [
        "M49001"
    ]

    # Cursor pagination walks all 5 items in sorted key order without repeats.
    seen: list[str] = []
    cursor = None
    while True:
        params = {"limit": 2, "sort": "key"} | ({"cursor": cursor} if cursor else {})
        page = client.get("/api/v1/entities/project", params=params, headers=env["read"])
        assert page.status_code == 200
        seen.extend(row["key"] for row in page.json())
        cursor = page.headers.get("x-next-cursor")
        if not cursor:
            break
    assert seen == sorted(i["key"] for i in items)

    # Cursor for wrong sort order is rejected with 422.
    first_page = client.get("/api/v1/entities/project?limit=2&sort=key", headers=env["read"])
    bad = client.get(
        "/api/v1/entities/project",
        params={"limit": 2, "sort": "updated", "cursor": first_page.headers["x-next-cursor"]},
        headers=env["read"],
    )
    assert bad.status_code == 422


def test_erp_events_references_and_kb_isolation(client: TestClient, env):
    for t in ("project", "customer"):
        client.put(f"/api/v1/entity-types/{t}", json={"label": t, "description": t}, headers=env["write"])
    client.put("/api/v1/entities/project/M47119", json={"label": "Valve Housing"}, headers=env["write"])
    client.put("/api/v1/entities/customer/C-1040", json={"label": "Helvetia MedTech AG"}, headers=env["write"])

    # Push global ERP delivery event + KB-scoped events in KB `a` and restricted KB `b`.
    payload = {
        "items": [
            {
                "external_id": "SO-2025-88412",
                "event_date": "2025-03-10",
                "category": "sales_order",
                "summary": "200 pcs of M47119 sold to Helvetia MedTech AG (SO-2025-88412, Batch B-2025-041)",
                "attributes": {"qty": 200, "unit": "pcs"},
                "entities": [
                    {"type": "project", "key": "M47119"},
                    {"type": "customer", "key": "C-1040"},
                ],
                "references": [
                    {"ref": "SO-2025-88412", "ref_type": "sales_order"},
                    {"ref": "B-2025-041", "ref_type": "batch"},
                ],
            },
            {
                "external_id": "KB-A-EV-1",
                "kb": "a",
                "event_date": "2025-05-01",
                "category": "milestone",
                "summary": "QA release in KB a",
                "entities": [{"type": "project", "key": "M47119"}],
            },
        ]
    }
    r1 = client.post("/api/v1/entity-events/bulk", json=payload, headers=env["write"])
    assert r1.status_code == 200 and r1.json() == {
        "created": 2,
        "updated": 0,
        "unchanged": 0,
        "unresolved_entities": [],
    }
    # Idempotent repeat push.
    r2 = client.post("/api/v1/entity-events/bulk", json=payload, headers=env["write"])
    assert r2.json()["unchanged"] == 2

    # Token scoped only to KB `a` cannot push an event tagged to KB `b`.
    kb_b_payload = {
        "items": [
            {
                "external_id": "KB-B-SECRET",
                "kb": "b",
                "event_date": "2025-06-01",
                "category": "note",
                "summary": "HR-only note in KB b",
                "entities": [{"type": "project", "key": "M47119"}],
            }
        ]
    }
    assert client.post("/api/v1/entity-events/bulk", json=kb_b_payload, headers=env["write"]).status_code == 404
    # Admin can push the KB `b` event.
    assert client.post("/api/v1/entity-events/bulk", json=kb_b_payload, headers=env["admin"]).status_code == 200

    # Anna (reads KB `a` only) sees global ERP event + KB `a` event, NEVER KB `b`'s event.
    anna_events = client.get(
        "/api/v1/entity-events?entity_type=project&entity_key=M47119", headers=env["anna"]
    ).json()
    assert [e["external_id"] for e in anna_events] == ["KB-A-EV-1", "SO-2025-88412"]
    so = next(e for e in anna_events if e["external_id"] == "SO-2025-88412")
    assert {r["ref"] for r in so["references"]} == {"SO-2025-88412", "B-2025-041"}
    assert {e["key"] for e in so["entities"]} == {"M47119", "C-1040"}
    assert client.get("/api/v1/entity-events?kb=b", headers=env["anna"]).status_code == 404

    # Delete removes the ERP event cleanly.
    assert client.delete("/api/v1/entity-events/SO-2025-88412", headers=env["write"]).status_code == 200
    assert client.delete("/api/v1/entity-events/SO-2025-88412", headers=env["write"]).status_code == 404


def test_explicit_document_links_and_kb_scope(client: TestClient, env):
    client.put("/api/v1/entity-types/project", json={"label": "Project", "description": "Project"}, headers=env["write"])
    client.put("/api/v1/entities/project/M47119", json={"label": "Valve Housing"}, headers=env["write"])

    # Push two documents into KB `a` through intake.push (offline, no OpenSearch needed).
    intake.push(
        "a", "SPEC-100", "A", "1", "Spec_M47119.md", io.BytesIO(b"# Spec\nValve housing"),
        {"title": "Valve Spec", "document_released_at": "2024-02-15"}, False,
    )
    intake.push(
        "a", "8D-200", "1", "1", "8D_200.md", io.BytesIO(b"# 8D\nReport"),
        {"title": "8D Report", "document_created_at": "2025-08-20"}, False,
    )

    # Token scoped to KB `a` cannot write links in KB `b`.
    assert (
        client.put(
            "/api/v1/kbs/b/entities/project/M47119/documents",
            json={"doc_ids": ["SPEC-100"]},
            headers=env["write"],
        ).status_code
        == 404
    )

    r = client.put(
        "/api/v1/kbs/a/entities/project/M47119/documents",
        json={"doc_ids": ["SPEC-100", "8D-200", "MISSING-999"]},
        headers=env["write"],
    )
    assert r.status_code == 200
    body = r.json()
    assert body["linked"] == 2 and body["unresolved_doc_ids"] == ["MISSING-999"]

    docs = client.get("/api/v1/kbs/a/entities/project/M47119/documents", headers=env["anna"]).json()
    assert [d["doc_id"] for d in docs] == ["8D-200", "SPEC-100"]  # newest first
    assert all(d["role"] == "subject" and d["source"] == "api" and d["confidence"] == 1.0 for d in docs)

    # Anna cannot query documents in KB `b`.
    assert client.get("/api/v1/kbs/b/entities/project/M47119/documents", headers=env["anna"]).status_code == 404

    # Replacing explicit links removes old ones.
    r2 = client.put(
        "/api/v1/kbs/a/entities/project/M47119/documents",
        json={"doc_ids": ["SPEC-100"]},
        headers=env["write"],
    )
    assert r2.status_code == 200 and r2.json()["removed"] == 2 and r2.json()["linked"] == 1
    docs2 = client.get("/api/v1/kbs/a/entities/project/M47119/documents", headers=env["anna"]).json()
    assert [d["doc_id"] for d in docs2] == ["SPEC-100"]


def test_admin_entities_overview_toggle_and_purge(client: TestClient, env):
    client.put("/api/v1/entity-types/customer", json={"label": "Customer", "description": "Cust"}, headers=env["write"])
    client.put(
        "/api/v1/entity-types/project",
        json={"label": "Project", "description": "Proj", "metadata_fields": ["extra.project_id"]},
        headers=env["write"],
    )
    client.put("/api/v1/entities/customer/C-1", json={"label": "Acme AG"}, headers=env["write"])
    client.put(
        "/api/v1/entities/project/M47119",
        json={
            "label": "Valve Housing",
            "aliases": ["47119"],
            "relations": [{"rel": "FOR_CUSTOMER", "target_type": "customer", "target_key": "C-1"}],
        },
        headers=env["write"],
    )
    client.post(
        "/api/v1/entity-events/bulk",
        json={
            "items": [
                {
                    "external_id": "SO-1",
                    "event_date": "2025-05-01",
                    "category": "sales_order",
                    "summary": "Order for M47119",
                    "entities": [{"type": "project", "key": "M47119"}],
                }
            ]
        },
        headers=env["write"],
    )

    # Non-admin gets 403.
    assert client.get("/api/v1/admin/entities/overview", headers=env["anna"]).status_code == 403

    ov = client.get("/api/v1/admin/entities/overview?kb=a", headers=env["admin"]).json()
    assert len(ov["types"]) == 2
    proj_type = next(t for t in ov["types"] if t["type"] == "project")
    assert proj_type["active_count"] == 1 and proj_type["alias_count"] == 1 and proj_type["erp_event_count"] == 1
    assert ov["kb_summary"]["kb"] == "a"
    assert ov["total"] == 2

    # Soft-deactivate and reactivate via PATCH.
    r_deact = client.patch("/api/v1/admin/entities/project/M47119", json={"active": False}, headers=env["admin"])
    assert r_deact.status_code == 200 and r_deact.json()["active"] is False
    ov_active = client.get("/api/v1/admin/entities/overview?type=project", headers=env["admin"]).json()
    assert ov_active["total"] == 0
    ov_all = client.get(
        "/api/v1/admin/entities/overview?type=project&include_inactive=true", headers=env["admin"]
    ).json()
    assert ov_all["total"] == 1 and ov_all["items"][0]["active"] is False

    r_act = client.patch("/api/v1/admin/entities/project/M47119", json={"active": True}, headers=env["admin"])
    assert r_act.status_code == 200 and r_act.json()["active"] is True

    # Permanently purge entity -> prunes orphaned event too.
    r_del = client.delete("/api/v1/admin/entities/project/M47119", headers=env["admin"])
    assert r_del.status_code == 200 and r_del.json()["events_deleted"] == 1
    assert client.get("/api/v1/entities/project/M47119", headers=env["read"]).status_code == 404

    # Permanently purge entity type -> deletes remaining entities under it.
    r_del_t = client.delete("/api/v1/admin/entity-types/customer", headers=env["admin"])
    assert r_del_t.status_code == 200 and r_del_t.json()["entities_deleted"] == 1
    assert [t["type"] for t in client.get("/api/v1/entity-types", headers=env["read"]).json()] == ["project"]


def _order(ext_id: str, day: str, quantity=None, unit=None, value=None, currency=None, **more) -> dict:
    return {"external_id": ext_id, "event_date": day, "category": "sales_order", "summary": ext_id,
            "quantity": quantity, "unit": unit, "value": value, "currency": currency,
            "entities": [{"type": "project", "key": "M47119"}], **more}


def _project(client: TestClient, env, *keys: str) -> None:
    client.put("/api/v1/entity-types/project", json={"label": "Project", "description": "P"}, headers=env["write"])
    for key in keys:
        assert client.put(f"/api/v1/entities/project/{key}", json={}, headers=env["write"]).status_code == 201


def test_years_net_deliveries_with_returns_and_invoices_with_credit_notes(client: TestClient, env):
    _project(client, env, "M47119")

    def event(category: str, ext_id: str, day: str, *amounts, **more) -> dict:
        return _order(ext_id, day, *amounts, **more) | {"category": category}

    line = {"references": [{"ref": "SO-9", "ref_type": "sales_order"}]}
    items = [
        _order("SO-9-10", "2024-02-01", 100, "pcs", 1000.5, "chf", **line),
        _order("SO-9-20", "2024-02-01", 20, "pcs", **line),  # a second line of the same order
        event("delivery", "DN-1", "2024-03-01", 100, "pcs"),
        event("delivery", "DN-2", "2024-04-01", 3, "kg"),
        event("delivery", "DN-3", "2024-04-01"),
        event("rma", "RMA-1", "2024-05-01", 12, "pcs"),
        event("rma", "RMA-2", "2025-01-01", 5, "pcs"),
        event("invoice", "RE-1", "2024-03-02", None, None, 1000.5, "CHF", references=["RE-1"]),
        event("Credit note", "GS-1", "2024-05-02", None, None, -120, "CHF"),
        event("invoice", "RE-2", "2024-03-02", None, None, 50, "EUR"),
        event("delivery", "DN-9", "2024-04-01", 999, "pcs", kb="b"),
    ]
    push = lambda: client.post("/api/v1/entity-events/bulk", json={"items": items}, headers=env["admin"]).json()  # noqa: E731
    assert push()["created"] == 11
    assert push()["unchanged"] == 11

    def get() -> dict:
        return client.get("/api/v1/kbs/a/entities/project/M47119/timeline", headers=env["anna"]).json()

    def order(tl: dict) -> dict:
        return next(e for e in tl["events"] if e["external_id"] == "SO-9-10")

    quantities = [{"unit": "kg", "delivered": 3, "returned": 0, "net": 3},
                  {"unit": "pcs", "delivered": 100, "returned": 12, "net": 88}]
    # Sales figures are off at first: no invoice, credit note or value anywhere.
    off = get()
    assert off["years"] == [
        {"year": 2025, "erp_events": 1, "documents": 0, "doc_events": 0, "orders": 0, "sales": [], "without_quantity": 0,
         "quantities": [{"unit": "pcs", "delivered": 0, "returned": 5, "net": -5}]},
        {"year": 2024, "erp_events": 6, "documents": 0, "doc_events": 0, "orders": 1, "sales": [], "without_quantity": 1,
         "quantities": quantities},
    ]
    assert off["counts"]["erp_events"] == 7 and not {"invoice", "credit_note"} & {e["category"] for e in off["events"]}
    assert (order(off)["quantity"], order(off)["value"], order(off)["currency"]) == (100, None, None)
    listed = client.get("/api/v1/entity-events?entity_type=project&entity_key=M47119", headers=env["read"]).json()
    assert "RE-1" not in {e["external_id"] for e in listed} and not any(e["value"] for e in listed)
    context = entities.context_documents("a", [{"type": "project", "key": "M47119"}])[0].content
    assert "DN-1" in context and "RE-1" not in context
    assert entities.suggest("a", "M47119")[0]["events"] == 7
    assert entities.objects_for_search("a", "RE-1", []) == []

    url = "/api/v1/admin/entity-settings"
    assert client.get(url, headers=env["admin"]).json() == {"sales_figures": False}
    assert client.put(url, json={"sales_figures": True}, headers=env["anna"]).status_code == 403
    assert client.put(url, json={"sales_figures": True}, headers=env["admin"]).status_code == 200
    on = get()
    assert on["years"][1]["sales"] == [{"currency": "CHF", "invoiced": 1000.5, "credited": 120, "net": 880.5},
                                       {"currency": "EUR", "invoiced": 50, "credited": 0, "net": 50}]
    assert on["years"][1]["quantities"] == quantities and on["counts"]["erp_events"] == 10
    assert (order(on)["value"], order(on)["currency"]) == (1000.5, "CHF")
    items[0]["quantity"] = 90
    assert push()["updated"] == 1


def test_a_timeline_by_years_keeps_the_empty_ones(client: TestClient, env):
    _project(client, env, "M47119")
    items = [_order("SO-1", "2020-12-31", 5), _order("SO-2", "2023-01-01"), _order("SO-3", "2023-12-31"), _order("SO-4", None)]
    client.post("/api/v1/entity-events/bulk", json={"items": items}, headers=env["write"])
    entities.db.run(lambda con: [con.execute(
        "INSERT INTO entity_document (kb, doc, entity_id, role, source, confidence, match_count, doc_date, updated_at)"
        " SELECT 'a', ?, id, ?, 'text', 1, 1, ?, '' FROM entity", row)
        for row in (("s.pdf", "subject", "2021-05-01"), ("m.pdf", "mention", "2019-05-01"), ("u.pdf", "subject", None))])

    def get(**params) -> dict:
        return client.get("/api/v1/kbs/a/entities/project/M47119/timeline", params=params, headers=env["anna"]).json()

    def shown(tl: dict) -> tuple[list, list]:
        return sorted(e["external_id"] for e in tl["events"]), sorted(d["doc"] for d in tl["documents"])

    assert [(y["year"], y["erp_events"], y["documents"]) for y in get()["years"]] == [
        (2023, 2, 0), (2022, 0, 0), (2021, 0, 1), (2020, 1, 0), (2019, 0, 1)]
    assert get(include_mentions=False)["years"][-1]["year"] == 2020
    assert shown(get(from_year=2023)) == (["SO-2", "SO-3", "SO-4"], ["u.pdf"])
    assert shown(get(from_year=2020, to_year=2021)) == (["SO-1"], ["s.pdf"])
    # Narrowed, the counts still cover everything.
    assert get(from_year=2023)["counts"]["erp_events"] == 4 and len(get(from_year=2023)["years"]) == 5


@pytest.mark.parametrize("wrong", [
    {"value": 10}, {"currency": "CHF"}, {"value": 10, "currency": "francs"}, {"unit": "pcs"},
    {"quantity": 5, "entities": [{"type": "project", "key": "M47119"}, {"type": "project", "key": "M47205"}]},
])
def test_an_amount_that_could_not_be_added_up_is_refused(client: TestClient, env, wrong):
    _project(client, env, "M47119", "M47205")
    r = client.post("/api/v1/entity-events/bulk", json={"items": [_order("SO-1", "2024-01-01") | wrong]}, headers=env["write"])
    assert r.status_code == 422, r.text


def test_a_search_leads_to_the_objects_named_and_those_its_documents_are_about(client: TestClient, env):
    _project(client, env, "M47119", "M47205", "M48010", "M49001")
    client.put("/api/v1/entities/project/M47119", json={"label": "Valve Housing", "aliases": ["HMT 9920"]}, headers=env["write"])
    client.post("/api/v1/entity-events/bulk", headers=env["admin"], json={"items": [
        _order("SO-77", "2024-01-01", references=["SO-77"]) | {"entities": [{"type": "project", "key": "M48010"}]},
        _order("SO-88", "2024-01-01", references=["SO-88"], kb="b") | {"entities": [{"type": "project", "key": "M49001"}]},
    ]})
    entities.db.run(lambda con: [con.execute(
        "INSERT INTO entity_document (kb, doc, entity_id, role, source, confidence, match_count, updated_at)"
        " SELECT 'a', ?, id, ?, 'text', 1, 1, '' FROM entity WHERE key = ?", row)
        for row in (("x.pdf", "subject", "M47205"), ("x.pdf", "mention", "M49001"))])

    def found(query: str, *docs: str) -> list[tuple[str, bool]]:
        return [(o["key"], o["named"]) for o in entities.objects_for_search("a", query, list(docs))]

    assert found("coating of M 47119, worn") == [("M47119", True)]
    assert found("complaint HMT 9920") == found("Valve Housing leaks") == found("valve") == [("M47119", True)]
    assert found("status of SO-77?") == [("M48010", True)]
    assert found("status of SO-88") == []  # an event of a KB this search is not on
    assert found("M47119 corrosion", "x.pdf") == [("M47119", True), ("M47205", False)]
    client.delete("/api/v1/entities/project/M47119", headers=env["write"])
    assert found("M47119") == []
