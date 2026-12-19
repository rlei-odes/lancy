"""Document search: grouping the pool into documents, documents named by the
query, the route."""

import asyncio

from fastapi.testclient import TestClient
from haystack import Document

from lancy import answering, api, auth, docsearch

PASSWORD = "correct horse battery"


def _passage(id: str, doc: str, rank: int, score: float, **meta) -> Document:
    return Document(id=id, content=f"text {id}", score=score, meta={
        "doc": doc, "kb": "a", "fused_rank": rank, "fused_score": 0.5, "candidates": 4, "found_by": ["vector"],
        **meta})


def test_documents_rank_by_their_best_passage():
    pool = [_passage("1", "b.pdf", 2, 0.9), _passage("2", "a.pdf", 1, 0.8), _passage("3", "b.pdf", 3, 0.7)]
    assert [[d.id for d in g] for g in docsearch.group(pool)] == [["1", "3"], ["2"]]
    many = [_passage(str(i), f"{i}.pdf", i, 1 - i / 100) for i in range(docsearch.MAX_DOCUMENTS + 5)]
    assert len(docsearch.group(many)) == docsearch.MAX_DOCUMENTS


class _Capture:
    def __init__(self):
        self.body = None

    async def search(self, index, body):
        self.body = body
        return {"hits": {"hits": []}}


def test_a_name_match_needs_every_word_in_the_path_or_the_dms_id():
    os_client = _Capture()
    asyncio.run(docsearch.named(os_client, "i", "a", "Zahnriemen KS*350", False, [{"term": {"x": 1}}]))
    by_name, by_id = os_client.body["query"]["bool"]["should"]
    assert [c["wildcard"]["doc"]["value"] for c in by_name["bool"]["filter"]] == ["*Zahnriemen*", "*KS\\*350*"]
    assert by_id == {"term": {"doc_id": {"value": "Zahnriemen KS*350", "case_insensitive": True}}}
    assert os_client.body["query"]["bool"]["filter"] == [{"term": {"kb": "a"}}, {"term": {"x": 1}}]
    assert os_client.body["collapse"] == {"field": "doc"}
    # A word of one character names nothing.
    os_client.body = None
    assert asyncio.run(docsearch.named(os_client, "i", "a", " x ", False, [])) == [] and os_client.body is None


def test_the_route_returns_documents_with_their_passages_and_the_named_ones(app_db, monkeypatch):
    client = TestClient(api.app)
    auth.create_local_user("admin", PASSWORD, "Admin", ["qm"], is_admin=True)
    admin = {"Authorization": f"Bearer {client.post('/api/v1/auth/login', json={'username': 'admin', 'password': PASSWORD}).json()['token']}"}
    client.cookies.clear()
    client.put("/api/v1/admin/kbs/a", json={"title": "A"}, headers=admin)
    client.put("/api/v1/admin/kbs/a/groups", json={"groups": ["qm"]}, headers=admin)

    asked = {}

    async def retrieve(query, kb, top_k, rerank, **kwargs):
        asked.update(top_k=top_k, rerank=rerank, explain=kwargs.get("explain"))
        return [
            _passage("1", "sop.pdf", 3, 0.95, doc_id="WI-1", document_type="SOP", found_by=["keyword", "vector"],
                     matched_terms=["Riemen"]),
            _passage("2", "8d.pdf", 1, 0.90),
            _passage("3", "sop.pdf", 2, 0.40, doc_id="WI-1", document_type="SOP", matched_terms=["riemen", "Spannung"]),
        ], {"embed": 1.0, "search": 2.0, "rerank": 3.0}

    async def named(os_client, index, kb, query, include_superseded, filters):
        return [Document(id="9", content="x", meta={"doc": "sop.pdf", "doc_id": "WI-1", "document_type": "SOP"})]

    monkeypatch.setattr(answering, "retrieve", retrieve)
    monkeypatch.setattr(docsearch, "named", named)
    r = client.post("/api/v1/search/documents", json={"query": "Riemen", "kb": "a"}, headers=admin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert asked == {"top_k": docsearch.POOL, "rerank": True, "explain": True}
    assert [(d["doc"], [p["id"] for p in d["passages"]]) for d in body["documents"]] == [("sop.pdf", ["1", "3"]), ("8d.pdf", ["2"])]
    sop = body["documents"][0]
    assert (sop["doc_id"], sop["document_type"], sop["score"], sop["found_by"]) == ("WI-1", "SOP", 0.95, ["keyword", "vector"])
    # The keyword hits of all its passages, each word once, as first seen.
    assert sop["matched_terms"] == ["Riemen", "Spannung"]
    assert [(d["doc"], d["score"], d["passages"]) for d in body["named"]] == [("sop.pdf", None, [])]
    assert body["candidates"] == 3 and set(body["timings_ms"]) == {"embed", "search", "rerank", "named"}
    # A KB the user does not read looks like one that does not exist.
    assert client.post("/api/v1/search/documents", json={"query": "x", "kb": "b"}, headers=admin).status_code == 404
    # Opening a name-matched document in the viewer sends no chunk IDs.
    assert client.get("/api/v1/kbs/a/passages", headers=admin).json() == []
    assert client.get("/api/v1/kbs/b/passages", headers=admin).status_code == 404


def test_a_saved_search_shows_its_result_again_without_searching(app_db, monkeypatch):
    client = TestClient(api.app)
    auth.create_local_user("admin", PASSWORD, "Admin", ["qm"], is_admin=True)
    admin = {"Authorization": f"Bearer {client.post('/api/v1/auth/login', json={'username': 'admin', 'password': PASSWORD}).json()['token']}"}
    client.cookies.clear()
    client.put("/api/v1/admin/kbs/a", json={"title": "A"}, headers=admin)
    client.put("/api/v1/admin/kbs/a/groups", json={"groups": ["qm"]}, headers=admin)
    client.post("/api/v1/admin/users", json={"username": "ben", "password": PASSWORD, "groups": ["qm"]}, headers=admin)
    ben = {"Authorization": f"Bearer {client.post('/api/v1/auth/login', json={'username': 'ben', 'password': PASSWORD}).json()['token']}"}
    client.cookies.clear()

    searched = []

    async def retrieve(query, kb, top_k, rerank, **kwargs):
        searched.append(query)
        return [_passage(str(len(searched)), "sop.pdf", 1, 0.9)], {"embed": 1.0, "search": 2.0, "rerank": 3.0}

    async def named(*args):
        return []

    monkeypatch.setattr(answering, "retrieve", retrieve)
    monkeypatch.setattr(docsearch, "named", named)
    r = client.post("/api/v1/searches", json={"query": "Riemen  Spannung", "kb": "a"}, headers=admin)
    assert r.status_code == 201, r.text
    saved = r.json()
    assert (saved["title"], saved["result"]["documents"][0]["passages"][0]["id"]) == ("Riemen Spannung", "1")
    assert [s["id"] for s in client.get("/api/v1/searches", headers=admin).json()] == [saved["id"]]
    # Opening it reads the saved result; nothing is searched.
    opened = client.get(f"/api/v1/searches/{saved['id']}", headers=admin).json()
    assert opened["result"] == saved["result"] and searched == ["Riemen  Spannung"]
    # The checked documents stay with it, also through a new search.
    assert client.patch(f"/api/v1/searches/{saved['id']}", json={"checked": ["sop.pdf"]}, headers=admin).json()["checked"] == ["sop.pdf"]
    again = client.post(f"/api/v1/searches/{saved['id']}/run", headers=admin).json()
    assert again["result"]["documents"][0]["passages"][0]["id"] == "2" and again["checked"] == ["sop.pdf"]
    assert again["updated_at"] >= saved["updated_at"]
    # The same search run again updates the saved one; another query is a search of its own.
    same = client.post("/api/v1/searches", json={"query": "Riemen Spannung", "kb": "a"}, headers=admin).json()
    assert (same["id"], same["checked"]) == (saved["id"], ["sop.pdf"])
    other = client.post("/api/v1/searches", json={"query": "Riemen", "kb": "a"}, headers=admin).json()
    assert other["id"] != saved["id"] and len(client.get("/api/v1/searches", headers=admin).json()) == 2
    # Another user's search does not exist for them; a deleted one is gone.
    assert client.get(f"/api/v1/searches/{saved['id']}", headers=ben).status_code == 404
    assert client.get("/api/v1/searches", headers=ben).json() == []
    assert client.delete(f"/api/v1/searches/{saved['id']}", headers=admin).status_code == 204
    assert client.get(f"/api/v1/searches/{saved['id']}", headers=admin).status_code == 404
    # A saved search with a filter can still be run again if the KB later drops that filter.
    assert client.put("/api/v1/admin/kbs/a/filters", json={"filters": [{"field": "document_type", "required": False}]},
                      headers=admin).status_code == 200
    filtered = client.post("/api/v1/searches", json={"query": "Riemen", "kb": "a", "filters": {"document_type": ["SOP"]}},
                           headers=admin).json()
    assert client.put("/api/v1/admin/kbs/a/filters", json={"filters": []}, headers=admin).status_code == 200
    assert client.post(f"/api/v1/searches/{filtered['id']}/run", headers=admin).status_code == 200
