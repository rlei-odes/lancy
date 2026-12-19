"""The LLM an admin sets at runtime (lancy.llm_settings), offline: a fresh app
database and a fake OpenAI-compatible endpoint."""

import json

import httpx
from fastapi.testclient import TestClient

from lancy import answer, api, auth, clients, llm_settings

PASSWORD = "correct horse battery"


def _endpoint(models=("gemma-4",), tool_calls=True):
    """An endpoint serving `models`, answering a required tool call (or not) and a JSON schema."""
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": m, "max_model_len": 69632} for m in models]})
        body = json.loads(request.content)
        if "tools" in body:
            calls = [{"id": "c1", "type": "function",
                      "function": {"name": "search", "arguments": '{"query": "M8 torque"}'}}] if tool_calls else None
            message = {"role": "assistant", "content": None if tool_calls else "25 Nm", "tool_calls": calls}
        else:
            message = {"role": "assistant", "content": '{"answer": "Bern"}'}
        return httpx.Response(200, json={"choices": [{"message": message}]})
    return lambda: httpx.AsyncClient(transport=httpx.MockTransport(handle))


def _login(client, name):
    r = client.post("/api/v1/auth/login", json={"username": name, "password": PASSWORD})
    client.cookies.clear()
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_an_admin_switches_the_llm_after_it_passes_the_check_and_resets_it(app_db, monkeypatch):
    monkeypatch.setattr(llm_settings, "_client", _endpoint())
    client = TestClient(api.app)
    auth.create_local_user("admin", PASSWORD, "Admin", [], is_admin=True)
    auth.create_local_user("anna", PASSWORD, "Anna", [], is_admin=False)
    admin, anna = _login(client, "admin"), _login(client, "anna")
    gemma = {"base_url": "http://llm.example:8000/v1", "model": "gemma-4", "reasoning_effort": "",
             "thinking_levels": ""}

    assert client.get("/api/v1/admin/llm", headers=anna).status_code == 403
    r = client.get("/api/v1/admin/llm", headers=admin).json()
    assert r["current"] == r["defaults"] and not r["saved"] and not r["api_key_set"]

    steps = client.post("/api/v1/admin/llm/check", headers=admin, json=gemma).json()
    assert [s["ok"] for s in steps] == [True, True, True, True]
    assert "69,632" in steps[1]["detail"]

    r = client.put("/api/v1/admin/llm", headers=admin, json=gemma).json()
    assert r["saved"] and r["current"]["model"] == "gemma-4"
    assert clients.llm.model == "gemma-4" and clients.llm.api_base_url == "http://llm.example:8000/v1"
    assert answer.thinking_levels() == [] and answer.thinking_default() is None
    assert client.get("/api/v1/auth/me", headers=anna).json()["thinking_levels"] == []

    # A restarted API: the deployment's until its start reads the saved ones.
    monkeypatch.setattr(llm_settings, "_current", None)
    assert llm_settings.current() == llm_settings.defaults()
    assert llm_settings.load().model == "gemma-4" and llm_settings.current().model == "gemma-4"

    r = client.delete("/api/v1/admin/llm", headers=admin).json()
    assert not r["saved"] and r["current"] == r["defaults"]
    assert clients.llm.model == r["defaults"]["model"]


def test_an_llm_that_fails_the_check_is_not_saved(app_db, monkeypatch):
    client = TestClient(api.app)
    auth.create_local_user("admin", PASSWORD, "Admin", [], is_admin=True)
    admin = _login(client, "admin")
    other = {"base_url": "http://llm.example:8000/v1", "model": "qwen4", "reasoning_effort": "",
             "thinking_levels": ""}

    monkeypatch.setattr(llm_settings, "_client", _endpoint(models=("gemma-4",)))
    steps = client.post("/api/v1/admin/llm/check", headers=admin, json=other).json()
    assert [s["ok"] for s in steps] == [True, False, None, None]
    r = client.put("/api/v1/admin/llm", headers=admin, json=other)
    assert r.status_code == 422 and "model" in r.json()["detail"]

    monkeypatch.setattr(llm_settings, "_client", _endpoint(models=("qwen4",), tool_calls=False))
    steps = client.post("/api/v1/admin/llm/check", headers=admin, json=other).json()
    assert [s["ok"] for s in steps] == [True, True, False, None]
    assert "--enable-auto-tool-choice" in steps[2]["detail"]
    assert not client.get("/api/v1/admin/llm", headers=admin).json()["saved"]

    # A default level must be one of the levels offered.
    r = client.put("/api/v1/admin/llm", headers=admin,
                   json=other | {"reasoning_effort": "max", "thinking_levels": "off,low,high"})
    assert r.status_code == 422
