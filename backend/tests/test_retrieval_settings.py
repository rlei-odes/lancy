"""Retrieval settings an admin changes at runtime (lancy.retrieval_settings),
offline: a fresh app database."""

from fastapi.testclient import TestClient

from lancy import api, auth

PASSWORD = "correct horse battery"


def test_retrieval_settings_replace_the_deployments_until_reset(app_db):
    from lancy import retrieval_settings

    client = TestClient(api.app)
    auth.create_local_user("admin", PASSWORD, "Admin", [], is_admin=True)
    auth.create_local_user("anna", PASSWORD, "Anna", [], is_admin=False)

    def login(name):
        r = client.post("/api/v1/auth/login", json={"username": name, "password": PASSWORD})
        client.cookies.clear()
        return {"Authorization": f"Bearer {r.json()['token']}"}

    admin, anna = login("admin"), login("anna")
    assert client.get("/api/v1/admin/retrieval", headers=anna).status_code == 403
    r = client.get("/api/v1/admin/retrieval", headers=admin).json()
    assert r["current"] == r["defaults"] and not r["saved"]
    assert client.put("/api/v1/admin/retrieval", headers=admin,
                      json={"rerank_candidates": 2, "answer_passages": 10, "agent_searches": 3}).status_code == 422
    r = client.put("/api/v1/admin/retrieval", headers=admin,
                   json={"rerank_candidates": 120, "answer_passages": 12, "agent_searches": 2}).json()
    assert r["saved"] and r["current"]["rerank_candidates"] == 120
    assert retrieval_settings.current().answer_passages == 12
    r = client.delete("/api/v1/admin/retrieval", headers=admin).json()
    assert not r["saved"] and r["current"] == r["defaults"]
