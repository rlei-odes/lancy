"""Deterministic entity linker and OpenSearch chunk tagging (lancy.entity_linker, ADR 0005).

Offline: runs against a fresh Turso app_db and a lightweight in-memory mock
AsyncOpenSearch client. Covers metadata matching, filename/title underscore
matching, alias specificity & false-positive traps, ERP event reference
bridging, chunk-level mentions vs. document-level subjects, same-type share,
co-occurrence promotion, OpenSearch bulk tagging, and cleanup on delete.
"""

import asyncio
from typing import Any

import pytest

from lancy import db, entities, entity_linker, search
from lancy.entity_linker import Catalog, ChunkInput


@pytest.fixture
def catalog_db(app_db):
    """Populate realistic master data (projects, customers, aliases, ERP events)."""
    entities.upsert_type(
        "project",
        "Project",
        "Customer project / sold part number",
        key_pattern=r"\bM\s?\d{5}\b",
        context_words=["Projekt", "Project", "Art.", "Part", "Teil"],
        metadata_fields=["extra.project_id", "extra.project_ids"],
    )
    entities.upsert_type(
        "customer",
        "Customer",
        "Customer company",
        context_words=["Kunde", "Customer"],
        metadata_fields=["extra.customer_id"],
    )

    entities.upsert_entity(
        "customer",
        "C-1040",
        label="Helvetia MedTech AG",
        aliases=[{"alias": "Helvetia MedTech AG", "kind": "name", "match_mode": "any"}],
    )
    entities.upsert_entity(
        "customer",
        "C-1085",
        label="Nordic Robotics AB",
        aliases=[{"alias": "Nordic Robotics AB", "kind": "name", "match_mode": "any"}],
    )

    entities.bulk_upsert_entities(
        "project",
        [
            {
                "key": "M47119",
                "label": "Valve Housing Titanium",
                "aliases": [
                    {"alias": "47119", "kind": "short_no"},
                    {"alias": "HMT-9920-V2", "kind": "customer_part_no"},
                ],
                "relations": [{"rel": "FOR_CUSTOMER", "target_type": "customer", "target_key": "C-1040"}],
            },
            {
                "key": "123456_A_003",
                "label": "Linear Actuator Shaft",
                "aliases": [
                    {"alias": "NR-ACT-300", "kind": "customer_part_no"},
                    {"alias": "123456", "kind": "legacy_id"},
                ],
                "relations": [{"rel": "FOR_CUSTOMER", "target_type": "customer", "target_key": "C-1085"}],
            },
            {"key": "M47205", "label": "Sensor Bracket PEEK"},
            {"key": "M48010", "label": "Gearbox Flange Alu"},
        ],
    )

    entities.bulk_upsert_erp_events(
        [
            {
                "external_id": "SO-2025-88412",
                "event_date": "2025-03-10",
                "category": "sales_order",
                "summary": "200 pcs of M47119 sold to Helvetia MedTech AG",
                "entities": [
                    {"type": "project", "key": "M47119"},
                    {"type": "customer", "key": "C-1040"},
                ],
                "references": [
                    {"ref": "SO-2025-88412", "ref_type": "sales_order"},
                    {"ref": "B-2025-041", "ref_type": "batch"},
                ],
            }
        ]
    )
    return Catalog.load()


def test_layer1_metadata_and_tag_inheritance(catalog_db: Catalog):
    chunks = [
        ChunkInput("c0", 0, "General surface roughness requirements Ra 0.8."),
        ChunkInput("c1", 1, "Cleaning instructions with ultrasonic bath."),
    ]
    res = catalog_db.match_document(
        kb="eng",
        doc="SPEC-1/A/1/Generic_Spec.pdf",
        doc_id="SPEC-1",
        title="Surface Specification",
        filename="Generic_Spec.pdf",
        metadata={"document_released_at": "2024-05-10", "extra": {"project_id": "M47119"}},
        chunks=chunks,
    )
    assert len(res.documents) == 1
    d = res.documents[0]
    assert (d.type, d.key, d.role, d.source, d.confidence, d.doc_date) == (
        "project",
        "M47119",
        "subject",
        "metadata",
        1.0,
        "2024-05-10",
    )
    # Every chunk inherits subject tags in OpenSearch even if the body never wrote M47119.
    assert res.chunk_tags == {
        "c0": (["project:M47119"], []),
        "c1": (["project:M47119"], []),
    }


def test_filename_underscore_and_comparison_title(catalog_db: Catalog):
    chunks = [ChunkInput("c0", 0, "Inspection passed.")]
    res1 = catalog_db.match_document(
        "eng", "D1/1/1/FAI_M47119_RevA.pdf", "D1", "First Article Inspection", "FAI_M47119_RevA.pdf", {}, chunks
    )
    assert [(d.key, d.role, d.source, d.confidence) for d in res1.documents] == [
        ("M47119", "subject", "title", 0.95)
    ]

    res2 = catalog_db.match_document(
        "eng",
        "D2/1/1/Spec_123456_A_003_Rev1.pdf",
        "D2",
        "Specification",
        "Spec_123456_A_003_Rev1.pdf",
        {},
        chunks,
    )
    assert [(d.key, d.role, d.source) for d in res2.documents] == [("123456_A_003", "subject", "title")]

    # Comparison title names two projects -> both become subject.
    res3 = catalog_db.match_document(
        "eng",
        "D3/1/1/Comparison.md",
        "D3",
        "Coating Comparison M47119 vs M47205",
        "Comparison.md",
        {},
        chunks,
    )
    assert {(d.key, d.role, d.source) for d in res3.documents} == {
        ("M47119", "subject", "title"),
        ("M47205", "subject", "title"),
    }


def test_aliases_context_words_and_false_positive_traps(catalog_db: Catalog):
    # Generic SOP full of trap numbers must match NOTHING.
    trap_chunks = [
        ChunkInput("c0", 0, "Drehmomentkalibrierung in der Endmontage. Standort CH-47119 Thun."),
        ChunkInput("c1", 1, "Jahresmenge ca. 123456 Stueck pro Jahr gemäss DIN Nr. 47119."),
        ChunkInput("c2", 2, "Lieferanten-Teilenummer SUP-88412 und Charge X-999."),
    ]
    res_trap = catalog_db.match_document(
        "eng", "SOP-1/A/1/SOP_Torque.md", "SOP-1", "Drehmomentkalibrierung", "SOP_Torque.md", {}, trap_chunks
    )
    assert res_trap.documents == [] and res_trap.chunks == []

    # Customer part number alias (HMT-9920-V2) in email body matches M47119.
    alias_chunks = [
        ChunkInput("c0", 0, "Dear team, regarding HMT-9920-V2 we noticed minor scratches on delivery."),
    ]
    res_alias = catalog_db.match_document(
        "eng", "EML-1/1/1/mail.eml", "EML-1", "Re: Delivery question", "mail.eml", {}, alias_chunks
    )
    assert [(d.key, d.role, d.source) for d in res_alias.documents] == [("M47119", "subject", "text")]

    # Bare short numeric alias WITH context word matches (with context-only confidence penalty).
    ctx_chunks = [
        ChunkInput("c0", 0, "Testprotokoll fuer Projekt 47119, Ergebnis i.O."),
        ChunkInput("c1", 1, "| Projekt | 47119 | bestanden |"),
    ]
    res_ctx = catalog_db.match_document(
        "eng", "T-1/1/1/2025-11-04_Test.md", "T-1", "Testprotokoll", "2025-11-04_Test.md", {}, ctx_chunks
    )
    assert len(res_ctx.documents) == 1
    d = res_ctx.documents[0]
    assert d.key == "M47119" and d.role == "subject" and d.confidence == 0.80 and d.doc_date == "2025-11-04"

    # Co-occurrence promotion: M47119 in chunk 0 activates bare "47119" in chunk 2 without context word.
    co_chunks = [
        ChunkInput("c0", 0, "Summary for M47119."),
        ChunkInput("c1", 1, "General notes."),
        ChunkInput("c2", 2, "See appendix table row 47119 for measurements."),
    ]
    res_co = catalog_db.match_document("eng", "R-1/1/1/r.md", "R-1", "Report", "r.md", {}, co_chunks)
    assert {c.chunk_id for c in res_co.chunks} == {"c0", "c2"}


def test_erp_event_reference_bridging(catalog_db: Catalog):
    # Complaint never mentions M47119 or C-1040 — only sales order SO-2025-88412 and batch B-2025-041.
    chunks = [
        ChunkInput("c0", 0, "8D Complaint Report regarding Sales Order SO-2025-88412, Batch B-2025-041."),
        ChunkInput("c1", 1, "Root cause: tool wear during final turning of batch B-2025-041."),
    ]
    res = catalog_db.match_document(
        "eng", "8D-1/1/1/8D_Complaint.md", "8D-1", "8D Customer Complaint", "8D_Complaint.md", {}, chunks
    )
    by_key = {d.key: d for d in res.documents}
    assert set(by_key.keys()) == {"M47119", "C-1040"}
    assert by_key["M47119"].source == "event_ref" and by_key["M47119"].role == "subject"
    assert by_key["C-1040"].source == "event_ref" and by_key["C-1040"].role == "subject"
    assert res.chunk_tags["c0"] == (["customer:C-1040", "project:M47119"], [])


def test_multi_project_mentions_isolate_chunks_and_same_type_share(catalog_db: Catalog):
    # Weekly meeting minutes: intro in chunk 0, four distinct projects in chunks 1..4.
    chunks = [
        ChunkInput("c0", 0, "Weekly production meeting agenda and attendees."),
        ChunkInput("c1", 1, "Topic 1: M47119 coating delivery delayed by 3 days."),
        ChunkInput("c2", 2, "Topic 2: M47205 fixture approved for series production."),
        ChunkInput("c3", 3, "Topic 3: 123456_A_003 shaft grinding tolerance reviewed."),
        ChunkInput("c4", 4, "Topic 4: M48010 anodizing sample sent to customer."),
    ]
    res = catalog_db.match_document(
        "eng", "MM-1/1/1/Weekly_2025-09-01.md", "MM-1", "Weekly Production Meeting", "Weekly_2025-09-01.md", {}, chunks
    )
    assert {d.key for d in res.documents} == {"M47119", "M47205", "123456_A_003", "M48010"}
    assert all(d.role == "mention" and d.match_share == 0.25 for d in res.documents)
    # Chunk tags isolate each project strictly to its own chunk!
    assert res.chunk_tags == {
        "c0": ([], []),
        "c1": ([], ["project:M47119"]),
        "c2": ([], ["project:M47205"]),
        "c3": ([], ["project:123456_A_003"]),
        "c4": ([], ["project:M48010"]),
    }

    # Same-type share: customer mentions must NOT dilute a project's share.
    mixed = [
        ChunkInput("m0", 0, "General introduction."),
        ChunkInput("m1", 1, "Discussion for M47119 with Helvetia MedTech AG."),
        ChunkInput("m2", 2, "Follow-up on M47119 measurements for Helvetia MedTech AG."),
    ]
    res_mixed = catalog_db.match_document("eng", "X/1/1/x.md", "X", "Notes", "x.md", {}, mixed)
    by_key = {d.key: d for d in res_mixed.documents}
    assert by_key["M47119"].role == "subject" and by_key["M47119"].match_share == 1.0
    assert by_key["C-1040"].role == "subject" and by_key["C-1040"].match_share == 1.0


class _FakeIndices:
    def __init__(self):
        self.created: set[str] = set()

    async def exists(self, index: str) -> bool:
        return index in self.created

    async def create(self, index: str, body: dict[str, Any]):
        self.created.add(index)
        return {"acknowledged": True}


class _FakeOS:
    """Minimal in-memory AsyncOpenSearch stub for offline linker & index-sync tests."""

    def __init__(self, hits: list[dict[str, Any]] | None = None):
        self.indices = _FakeIndices()
        self.hits = hits or []
        self.bulk_calls: list[list[dict[str, Any]]] = []
        self.search_calls: list[dict[str, Any]] = []

    async def search(self, index: str, body: dict[str, Any], **_kw):
        self.search_calls.append({"index": index, "body": body})
        if body.get("size") == 0 and "aggs" in body:
            docs = sorted({h["_source"]["doc"] for h in self.hits})
            return {
                "aggregations": {
                    "kbs": {
                        "buckets": [{"key": "eng", "docs": {"buckets": [{"key": d} for d in docs]}}]
                    }
                }
            }
        return {"hits": {"hits": self.hits}}

    async def bulk(self, body: list[dict[str, Any]], **_kw):
        self.bulk_calls.append(body)
        return {"errors": False, "items": []}


def test_link_document_fast_exit_when_no_entities(app_db):
    os_client = _FakeOS()
    stats = asyncio.run(entity_linker.link_document(os_client, "eng", "any/doc.pdf"))
    assert stats == {"documents": 0, "chunks_linked": 0, "chunks_tagged": 0}
    assert os_client.search_calls == [] and os_client.bulk_calls == []


def test_link_document_persists_tags_preserves_api_links_and_unlinks(catalog_db: Catalog):
    hits = [
        {
            "_id": "chunk-0",
            "_source": {
                "doc": "DOC-1/1/1/Notes.md",
                "doc_id": "DOC-1",
                "title": "Notes",
                "chunk_index": 0,
                "part": "",
                "document_released_at": "2025-10-01",
                "content": "General intro.",
            },
        },
        {
            "_id": "chunk-1",
            "_source": {
                "doc": "DOC-1/1/1/Notes.md",
                "doc_id": "DOC-1",
                "title": "Notes",
                "chunk_index": 1,
                "part": "",
                "document_released_at": "2025-10-01",
                "content": "Small mention of M47205 here.",
            },
        },
    ]
    # Pre-insert an explicit source='api' link to M47119.
    m47119 = entities.get_entity("project", "M47119")
    assert m47119 is not None
    db.run(
        lambda con: con.execute(
            """INSERT INTO entity_document
                 (kb, doc, doc_id, entity_id, role, source, confidence, match_count, match_share, doc_date, updated_at)
               VALUES ('eng', 'DOC-1/1/1/Notes.md', 'DOC-1', ?, 'subject', 'api', 1.0, 0, NULL, '2025-10-01', '2025-10-01T00:00:00Z')""",
            (m47119["id"],),
        )
    )

    os_client = _FakeOS(hits)
    stats = asyncio.run(entity_linker.link_document(os_client, "eng", "DOC-1/1/1/Notes.md"))
    assert stats == {"documents": 2, "chunks_linked": 1, "chunks_tagged": 2}

    # Explicit API link preserved, mention link added.
    docs_m47119 = entities.list_entity_documents("eng", "project", "M47119")
    docs_m47205 = entities.list_entity_documents("eng", "project", "M47205")
    assert len(docs_m47119) == 1 and docs_m47119[0]["source"] == "api" and docs_m47119[0]["role"] == "subject"
    assert len(docs_m47205) == 1 and docs_m47205[0]["source"] == "text" and docs_m47205[0]["role"] == "mention"

    # Bulk update tagged both chunks with subject M47119 and only chunk-1 with mention M47205.
    bulk = os_client.bulk_calls[0]
    assert bulk[1]["doc"] == {"entities_subject": ["project:M47119"], "entities_mention": []}
    assert bulk[3]["doc"] == {"entities_subject": ["project:M47119"], "entities_mention": ["project:M47205"]}

    # Sync entities into `<index>-entities` works cleanly.
    n_synced = asyncio.run(entity_linker.sync_type_to_index(os_client, "project"))
    assert n_synced == 4 and search.entities_index() in os_client.indices.created

    # Candidate discovery returns matching docs for retroactive linking.
    cands = asyncio.run(entity_linker.find_candidate_docs_for_entity(os_client, m47119["id"]))
    assert cands == [("eng", "DOC-1/1/1/Notes.md")]

    # Cleanup removes links cleanly.
    removed = entity_linker.unlink_documents("eng", ["DOC-1/1/1/Notes.md"])
    assert removed == 2
    assert entities.list_entity_documents("eng", "project", "M47119") == []
    assert entities.list_entity_documents("eng", "project", "M47205") == []
