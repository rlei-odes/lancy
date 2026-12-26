"""Metadata filters per KB (lancy.filters): the checks and clauses offline;
the filter inside the hybrid search, the facets and the flat_object quirk
against OpenSearch (service)."""

import asyncio
import io
from datetime import date

import pytest
from fastapi.testclient import TestClient
from haystack import Document

from lancy import api, auth, filters, intake, search
from lancy.config import settings
from lancy.filters import DateFilter, KbFilter

PASSWORD = "correct horse battery"


# ── Offline ──────────────────────────────────────────────────────────────────


def test_config_takes_fixed_fields_and_extra_keys_only():
    filters.check_config([KbFilter(field="document_type", required=True), KbFilter(field="extra.plant.site")])
    for bad in ([KbFilter(field="content")], [KbFilter(field="extra.")], [KbFilter(field="extra")],
                [KbFilter(field="language"), KbFilter(field="language")],
                [KbFilter(field="detected_language", required=True)]):
        with pytest.raises(ValueError):
            filters.check_config(bad)


def test_the_default_period_is_the_last_years_of_one_date_field():
    released = KbFilter(field="document_released_at", last_years=6)
    offered = [KbFilter(field="document_type"), released]
    filters.check_config(offered)
    assert filters.dump(filters.default_filters(offered, date(2026, 12, 26))) == {"document_released_at": {"from": "2020-12-26"}}
    assert filters.default_filters([KbFilter(field="document_released_at", last_years=1)], date(2028, 2, 29)) == {
        "document_released_at": DateFilter(from_=date(2027, 2, 28))}
    assert filters.default_filters([KbFilter(field="document_released_at")], date(2026, 12, 26)) == {}
    for bad in ([KbFilter(field="document_type", last_years=6)],
                [released, KbFilter(field="document_created_at", last_years=2)]):
        with pytest.raises(ValueError):
            filters.check_config(bad)


def test_a_filter_names_only_offered_fields_with_values_of_their_kind():
    offered = [KbFilter(field="document_type"), KbFilter(field="document_released_at")]
    assert filters.check({"document_type": ["SOP"], "document_released_at": DateFilter(years=[2026])}, offered) == {
        "document_type": ["SOP"], "document_released_at": DateFilter(years=[2026])}
    # Empty fields are dropped, not matched against nothing.
    assert filters.check({"document_type": [], "document_released_at": DateFilter()}, offered) == {}
    for bad in ({"language": ["de"]}, {"document_type": DateFilter(years=[2026])},
                {"document_released_at": ["2026"]}):
        with pytest.raises(ValueError):
            filters.check(bad, offered)


def test_clauses_match_any_value_and_any_year():
    clauses = filters.clauses({
        "document_type": ["SOP", "8D-Bericht"],
        "extra.plant.site": ["W1"],
        "document_released_at": DateFilter(from_=date(2024, 3, 1), years=[2026, 2024]),
    })
    assert clauses[0] == {"terms": {"document_type": ["SOP", "8D-Bericht"]}}
    assert clauses[1] == {"terms": {"extra.plant.site": ["W1"]}}
    assert clauses[2] == {"range": {"document_released_at": {"gte": "2024-03-01"}}}
    assert clauses[3]["bool"]["should"] == [
        {"range": {"document_released_at": {"gte": "2024-01-01", "lt": "2025-01-01"}}},
        {"range": {"document_released_at": {"gte": "2026-01-01", "lt": "2027-01-01"}}},
    ]


def test_dump_and_load_round_trip():
    f = {"language": ["de"], "document_released_at": DateFilter.model_validate({"from": "2025-01-01", "years": [2026]})}
    assert filters.dump(f) == {"language": ["de"], "document_released_at": {"from": "2025-01-01", "years": [2026]}}
    assert filters.load(filters.dump(f)) == f


def test_required_fields_are_checked_in_the_pushed_metadata():
    offered = [KbFilter(field="document_type", required=True), KbFilter(field="extra.plant.site", required=True),
               KbFilter(field="language")]
    assert filters.missing({"document_type": "SOP", "plant": {"site": "W1"}}, offered) == []
    assert filters.missing({"document_type": "", "plant": {"name": "W1"}}, offered) == [
        "document_type", "extra.plant.site"]


def test_readers_get_the_default_period_with_the_kb_and_api_requests_do_not(app_db):
    client = TestClient(api.app)
    auth.create_local_user("admin", PASSWORD, "Admin", ["qm"], is_admin=True)
    admin = _login(client, "admin")
    client.put("/api/v1/admin/kbs/a", json={"title": "A"}, headers=admin)
    client.put("/api/v1/admin/kbs/a/groups", json={"groups": ["qm"]}, headers=admin)
    assert client.get("/api/v1/auth/me", headers=admin).json()["kbs"] == [{"name": "a", "title": "A", "default_filters": {}}]
    offered = {"filters": [{"field": "document_released_at", "last_years": 6}]}
    assert client.put("/api/v1/admin/kbs/a/filters", headers=admin, json=offered).status_code == 200
    [kb] = client.get("/api/v1/auth/me", headers=admin).json()["kbs"]
    assert set(kb["default_filters"]) == {"document_released_at"}
    assert date.fromisoformat(kb["default_filters"]["document_released_at"]["from"]).year == date.today().year - 6
    assert client.get("/api/v1/kbs", headers=admin).json() == [kb]
    # It is taken as given by a new conversation; one without it has no filter.
    r = client.post("/api/v1/conversations", headers=admin, json={"kb": "a", "filters": kb["default_filters"]})
    assert r.json()["filters"] == kb["default_filters"]
    assert client.post("/api/v1/conversations", headers=admin, json={"kb": "a"}).json()["filters"] == {}
    assert client.put("/api/v1/admin/kbs/a/filters", headers=admin,
                      json={"filters": [{"field": "document_released_at", "last_years": 0}]}).status_code == 422


def test_pasted_lines_match_dms_numbers_paths_and_file_names():
    documents = [
        {"doc": "SPEC-1/B/1/Spec%20%C3%96l.pdf", "doc_id": "SPEC-1", "current": True},
        {"doc": "SPEC-1/A/1/Spec%20%C3%96l.pdf", "doc_id": "SPEC-1", "current": False},
        {"doc": "dms/8d/8D-2026-007_KS350.docx", "doc_id": None, "current": True},
    ]
    result = search.match_lines(["spec-1", " dms/8d/8D-2026-007_KS350.docx ", "8d-2026-007_ks350.docx", "", "nope"],
                                documents)
    # A DMS number names its current version only; a file name every version.
    assert result["found"] == [
        {"line": "spec-1", "doc": "SPEC-1/B/1/Spec%20%C3%96l.pdf"},
        {"line": "dms/8d/8D-2026-007_KS350.docx", "doc": "dms/8d/8D-2026-007_KS350.docx"},
        {"line": "8d-2026-007_ks350.docx", "doc": "dms/8d/8D-2026-007_KS350.docx"},
    ]
    assert result["missing"] == ["nope"]
    assert search.match_lines(["Spec Öl.pdf"], documents)["found"] == [
        {"line": "Spec Öl.pdf", "doc": d} for d in ("SPEC-1/A/1/Spec%20%C3%96l.pdf", "SPEC-1/B/1/Spec%20%C3%96l.pdf")]


def _login(client, username) -> dict:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    assert r.status_code == 200, r.text
    client.cookies.clear()
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_admin_sets_filters_and_requests_are_checked_against_them(app_db, monkeypatch):
    client = TestClient(api.app)
    auth.create_local_user("admin", PASSWORD, "Admin", ["qm"], is_admin=True)
    admin = _login(client, "admin")
    client.put("/api/v1/admin/kbs/a", json={"title": "A"}, headers=admin)
    client.put("/api/v1/admin/kbs/a/groups", json={"groups": ["qm"]}, headers=admin)

    r = client.put("/api/v1/admin/kbs/a/filters", headers=admin, json={"filters": [
        {"field": "document_type", "required": True}, {"field": "document_released_at"}]})
    assert r.status_code == 200
    assert client.get("/api/v1/admin/kbs", headers=admin).json()[0]["filters"] == [
        {"field": "document_type", "required": True, "last_years": None},
        {"field": "document_released_at", "required": False, "last_years": None}]
    assert client.put("/api/v1/admin/kbs/a/filters", headers=admin,
                      json={"filters": [{"field": "content"}]}).status_code == 422
    assert client.put("/api/v1/admin/kbs/x/filters", headers=admin, json={"filters": []}).status_code == 404

    # A conversation keeps its filter; one on a field the KB does not offer is refused.
    r = client.post("/api/v1/conversations", headers=admin, json={
        "kb": "a", "filters": {"document_type": ["SOP"], "document_released_at": {"years": [2025, 2026]}}})
    assert r.status_code == 201
    assert r.json()["filters"] == {"document_type": ["SOP"], "document_released_at": {"years": [2025, 2026]}}
    assert client.post("/api/v1/conversations", headers=admin,
                       json={"kb": "a", "filters": {"language": ["de"]}}).status_code == 422
    assert client.get("/api/v1/kbs/a/chunks?filters=%7B%22language%22%3A%5B%22de%22%5D%7D",
                      headers=admin).status_code == 422
    assert client.get("/api/v1/kbs/a/chunks?filters=not-json", headers=admin).status_code == 422

    # The filter values: readers of the KB and admins (the documents page);
    # nobody else, and no KB that does not exist.
    from lancy.routes import search as search_routes

    async def no_facets(os_client, index, kb, offered):
        return [{"field": f.field} for f in offered]
    monkeypatch.setattr(search_routes, "facets", no_facets)
    assert client.get("/api/v1/kbs/a/filters", headers=admin).json()[0] == {"field": "document_type"}
    client.put("/api/v1/admin/kbs/b", json={"title": "B"}, headers=admin)
    assert client.get("/api/v1/kbs/b/filters", headers=admin).status_code == 200
    assert client.get("/api/v1/kbs/x/filters", headers=admin).status_code == 404
    client.post("/api/v1/admin/users", json={"username": "ben", "password": PASSWORD, "groups": ["hr"]}, headers=admin)
    assert client.get("/api/v1/kbs/a/filters", headers=_login(client, "ben")).status_code == 404

    # A push without a required field is refused before anything is stored.
    r = client.put("/api/v1/kbs/a/documents/D-1/revisions/A/versions/1", headers=admin,
                   files={"file": ("d.pdf", b"x")}, data={"metadata": '{"title": "D"}'})
    assert r.status_code == 422 and "document_type" in r.json()["detail"]
    assert intake.list_versions("a") == []


# ── Against OpenSearch ───────────────────────────────────────────────────────

KB = "t"
CHUNKS = [
    ("sop.pdf", {"document_type": "SOP", "document_released_at": "2024-05-01", "detected_language": "de"}),
    ("8d.docx", {"document_type": "8D-Bericht", "document_released_at": "2026-02-10", "detected_language": "de"}),
    ("manual.pdf", {"document_type": "Betriebsanleitung", "document_released_at": "2025-11-30",
                    "detected_language": "en"}),
    ("note.md", {}),  # a corpus document without metadata
]


async def _write(store, os_client) -> None:
    await store.write_documents_async([
        Document(content=f"Klingenhärte {doc}", embedding=[1.0] * settings().embed_dim,
                 meta={"kb": KB, "doc": doc, "part": "", "chunk_index": 0, **meta})
        for doc, meta in CHUNKS
    ])
    await os_client.indices.refresh(index=settings().index)


async def _search(os_client, metadata: filters.Filters) -> list[str]:
    retriever = search.HybridRetriever(os_client, settings().index, "lancy-minmax")
    documents = (await retriever.run_async(
        query="Klingenhärte", query_embedding=[1.0] * settings().embed_dim, kbs=[KB], top_k=10,
        filters=filters.clauses(metadata),
    ))["documents"]
    return sorted(d.meta["doc"] for d in documents)


@pytest.mark.service
def test_the_filter_holds_in_both_sub_queries(test_index):
    async def run():
        from lancy import db
        await db.init()
        store, os_client = search.document_store(), search.client()
        try:
            await _write(store, os_client)
            assert await _search(os_client, {}) == ["8d.docx", "manual.pdf", "note.md", "sop.pdf"]
            assert await _search(os_client, {"document_type": ["SOP", "8D-Bericht"]}) == ["8d.docx", "sop.pdf"]
            assert await _search(os_client, {"detected_language": ["en"]}) == ["manual.pdf"]
            years = {"document_released_at": DateFilter(years=[2024, 2026])}
            assert await _search(os_client, years) == ["8d.docx", "sop.pdf"]
            since = {"document_released_at": DateFilter(from_=date(2025, 1, 1), to=date(2025, 12, 31))}
            assert await _search(os_client, since) == ["manual.pdf"]
            # The k-NN sub-query alone would return every chunk (same vector):
            # with a keyword nobody matches, the filter still holds.
            retriever = search.HybridRetriever(os_client, settings().index, "lancy-minmax")
            knn_only = (await retriever.run_async(
                query="zzzz", query_embedding=[1.0] * settings().embed_dim, kbs=[KB], top_k=10,
                filters=filters.clauses({"document_type": ["SOP"]})))["documents"]
            assert [d.meta["doc"] for d in knn_only] == ["sop.pdf"]

            facets = await filters.facets(os_client, settings().index, KB, [
                KbFilter(field="document_type"), KbFilter(field="document_released_at")])
            assert facets[0]["values"] == [{"value": v, "documents": 1} for v in ("8D-Bericht", "Betriebsanleitung", "SOP")]
            assert facets[1]["years"] == [{"year": y, "documents": 1} for y in (2024, 2025, 2026)]
            assert (facets[1]["min"], facets[1]["max"]) == ("2024-05-01", "2026-02-10")
            fields = {f["field"]: f["documents"] for f in (await filters.candidates(os_client, settings().index, KB))["fields"]}
            assert fields["document_type"] == 3 and fields["author"] == 0
        finally:
            await os_client.close()
            await store.close_async()

    asyncio.run(run())


@pytest.mark.service
def test_an_explained_search_names_the_sub_queries_with_their_scores(test_index):
    async def run():
        from lancy import db
        await db.init()
        store, os_client = search.document_store(), search.client()
        try:
            await _write(store, os_client)
            await search.ensure_search_pipelines(os_client)
            retriever = search.HybridRetriever(os_client, settings().index, "lancy-minmax")
            documents = (await retriever.run_async(
                query="Klingenhärte", query_embedding=[1.0] * settings().embed_dim, kbs=[KB], top_k=10, explain=True,
            ))["documents"]
            assert documents
            for d in documents:
                # Every chunk holds the word and the query's vector.
                assert d.meta["found_by"] == ["keyword", "vector"]
                assert d.meta["sub_scores"]["keyword"]["raw"] > 0
                assert d.meta["sub_scores"]["vector"]["raw"] == pytest.approx(1.0)
                assert d.meta["matched_terms"] == ["Klingenhärte"]
            # Without explain: who found it, no more.
            plain = (await retriever.run_async(
                query="Klingenhärte", query_embedding=[1.0] * settings().embed_dim, kbs=[KB], top_k=10,
            ))["documents"]
            assert plain[0].meta["found_by"] == ["keyword", "vector"] and "sub_scores" not in plain[0].meta
        finally:
            await os_client.close()
            await store.close_async()

    asyncio.run(run())


@pytest.mark.service
def test_documents_named_by_the_query_come_once_each_under_the_filter(test_index):
    async def run():
        from lancy import db, docsearch
        await db.init()
        store, os_client = search.document_store(), search.client()
        try:
            await _write(store, os_client)
            await store.write_documents_async([Document(
                content="Klingenhärte Teil 2", embedding=[1.0] * settings().embed_dim,
                meta={"kb": KB, "doc": "sop.pdf", "part": "", "chunk_index": 1, "document_type": "SOP"})])
            await os_client.indices.refresh(index=settings().index)
            named = await docsearch.named(os_client, settings().index, KB, "SOP", False, [])
            assert [d.meta["doc"] for d in named] == ["sop.pdf"]
            assert await docsearch.named(os_client, settings().index, KB, "sop", False,
                                         filters.clauses({"document_type": ["8D-Bericht"]})) == []
        finally:
            await os_client.close()
            await store.close_async()

    asyncio.run(run())


@pytest.mark.service
def test_a_scope_reads_its_documents_in_order_and_estimates_their_size(test_index, monkeypatch):
    async def run():
        import httpx

        from lancy import clients, db, scope
        await db.init()
        store, os_client = search.document_store(), search.client()
        # The API's client for vLLM's /tokenize, which the estimate calls.
        monkeypatch.setattr(clients, "http", httpx.AsyncClient(timeout=60))
        try:
            await store.write_documents_async([
                Document(content=f"Abschnitt {i}", embedding=[1.0] * settings().embed_dim,
                         meta={"kb": KB, "doc": doc, "part": "", "chunk_index": i, "tokens": 100})
                for doc, i in (("b.pdf", 1), ("a.pdf", 0), ("b.pdf", 0), ("other.pdf", 0))
            ])
            await os_client.indices.refresh(index=settings().index)
            read = await scope.chunks(os_client, settings().index, KB, ["b.pdf", "a.pdf"])
            assert [(d.meta["doc"], d.meta["chunk_index"]) for d in read] == [("b.pdf", 0), ("b.pdf", 1), ("a.pdf", 0)]
            size = await scope.estimate(os_client, settings().index, KB, ["b.pdf", "a.pdf"])
            assert [(d["doc"], d["tokens"], d["chunks"]) for d in size["documents"]] == [("b.pdf", 200, 2), ("a.pdf", 100, 1)]
            # The chunks with the margin, and the prompt around them.
            assert size["tokens"] > round((300 + 3 * scope.SOURCE_OVERHEAD) * scope.ESTIMATE_MARGIN) and size["fits"]
            assert size["budget"] <= settings().document_read_tokens
        finally:
            await clients.http.aclose()
            await os_client.close()
            await store.close_async()

    asyncio.run(run())


@pytest.mark.service
def test_extra_keys_filter_in_opensearch_and_list_from_the_app_database(test_index):
    """flat_object keys filter by terms; their values come from the pushed
    metadata, since OpenSearch cannot aggregate them."""
    async def run():
        from lancy import db
        await db.init()
        store, os_client = search.document_store(), search.client()
        try:
            for doc_id, plant in (("D-1", {"site": "W1", "line": "KM"}), ("D-2", {"site": "W2"})):
                metadata = {"title": doc_id, "plant": plant}
                await asyncio.to_thread(intake.push, KB, doc_id, "A", "1", f"{doc_id}.pdf", io.BytesIO(doc_id.encode()), metadata,
                                        False)
                job = await asyncio.to_thread(intake.claim_job)
                await store.write_documents_async([Document(
                    content="Klingenhärte", embedding=[1.0] * settings().embed_dim,
                    meta={"kb": KB, "doc": intake.doc_path(doc_id, "A", "1", f"{doc_id}.pdf"), "part": "",
                          "chunk_index": 0, **intake.chunk_meta(doc_id, "A", "1", metadata)})])
                await os_client.indices.refresh(index=settings().index)
                await intake.complete_job(os_client, job, 1, [])

            assert await _search(os_client, {"extra.plant.site": ["W2"]}) == ["D-2/A/1/D-2.pdf"]
            facets = await filters.facets(os_client, settings().index, KB, [KbFilter(field="extra.plant.site")])
            assert facets[0]["values"] == [{"value": "W1", "documents": 1}, {"value": "W2", "documents": 1}]
            fields = (await filters.candidates(os_client, settings().index, KB))["fields"]
            assert {"field": "extra.plant.site", "kind": "keyword", "documents": 2} in fields

            # The quirk: a terms aggregation on a key also counts the other
            # keys' values, as placeholder buckets.
            body = {"size": 0, "aggs": {"a": {"terms": {"field": "extra.plant.site"}}}}
            buckets = (await os_client.search(index=settings().index, body=body))["aggregations"]["a"]["buckets"]
            assert any(b["key"].startswith("java.lang.Object@") for b in buckets)
        finally:
            await os_client.close()
            await store.close_async()

    asyncio.run(run())
