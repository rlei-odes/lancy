"""Conversations (lancy.conversations and the API's routes), offline: a fresh
app database, a scripted LLM in place of Gemma, dictionaries in place of
retrieval and the chunk lookup."""

import asyncio
import json

import httpx
import httpx2
import openai
import opensearchpy
import pytest
from fastapi.testclient import TestClient
from haystack import Document, component
from haystack.dataclasses import ChatMessage, StreamingChunk, ToolCall

from lancy import analysis, answer, answering, api, auth, clients, db, scope, search, usage
from lancy.config import settings

PASSWORD = "correct horse battery"

CHUNKS = {
    "a": Document(id="a", content="Ursache: Spannfrequenz 120 Hz", meta={"doc": "8D.docx", "doc_title": "8D"}),
    "b": Document(id="b", content="Riemen KS 350", meta={"doc": "Liste.xlsx", "doc_title": "Liste"}),
    "c": Document(id="c", content="Freigabe: M. Keller", meta={"doc": "WI.docx", "doc_title": "WI Rev B"}),
}
SEARCHES = {"Warum riss der Zahnriemen?": ["b", "a"], "Freigabe WI-SRV-011 Rev. B": ["c"]}


@component
class ScriptedLlm:
    """Agent turns: each scripted search, then done. Answer calls: one claim
    citing S1. Keeps every message list it was sent."""

    def __init__(self):
        self.searches: list[str] = []
        self.cite = "S1"
        self.calls: list[list[ChatMessage]] = []

    @component.output_types(replies=list[ChatMessage])
    def run(self, messages: list[ChatMessage], tools=None, **kwargs):
        raise NotImplementedError

    @component.output_types(replies=list[ChatMessage])
    async def run_async(self, messages: list[ChatMessage], tools=None, **kwargs):
        self.calls.append(messages)
        if tools:
            if self.searches:
                call = ToolCall(tool_name="search", arguments={"query": self.searches.pop(0)})
            else:
                call = ToolCall(tool_name="done", arguments={"parts": [{"part": "all", "source": "S1"}]})
            return {"replies": [ChatMessage.from_assistant(tool_calls=[call])]}
        data = {"status": "answered", "claims": [{"layout": "sentence", "text": "Claim.", "citations": [{"source": self.cite, "quote": ""}]}],
                "missing": ""}
        text = json.dumps(data)
        if callback := kwargs.get("streaming_callback"):
            for i in range(0, len(text), 7):
                await callback(StreamingChunk(content=text[i:i + 7]))
        return {"replies": [ChatMessage.from_assistant(text, meta={"finish_reason": "stop"})]}


@pytest.fixture
def llm(monkeypatch):
    async def retrieve(query, kb, top_k, rerank, *args, include_superseded=False, **kwargs):
        found = [CHUNKS[i] for i in SEARCHES.get(query, [])][:top_k]
        # Ranked among a pool of 30, as answering.retrieve notes it.
        return [Document(id=d.id, content=d.content, meta=dict(d.meta, candidates=30), score=0.9) for d in found], {"search": 1.0}

    async def by_ids(os_client, index, ids, kbs, include_superseded=False, filters=None):
        by_ids.asked.append(list(ids))
        return [Document(id=i, content=CHUNKS[i].content, meta=dict(CHUNKS[i].meta), score=0.0) for i in ids]

    by_ids.asked = []
    monkeypatch.setattr(answering, "retrieve", retrieve)
    monkeypatch.setattr(search, "by_ids", by_ids)
    monkeypatch.setattr(clients, "os_client", None)
    scripted = ScriptedLlm()
    scripted.by_ids = by_ids
    monkeypatch.setattr(clients, "llm", scripted)
    return scripted


def _login(client, username) -> dict:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    assert r.status_code == 200, r.text
    client.cookies.clear()
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture
def users(app_db):
    """An admin, KB `a` for group qm and KB `b` for hr; anna and ben in qm."""
    client = TestClient(api.app)
    auth.create_local_user("admin", PASSWORD, "Admin", ["qm"], is_admin=True)
    admin = _login(client, "admin")
    for kb, group in (("a", "qm"), ("b", "hr")):
        client.put(f"/api/v1/admin/kbs/{kb}", json={"title": kb.upper()}, headers=admin)
        client.put(f"/api/v1/admin/kbs/{kb}/groups", json={"groups": [group]}, headers=admin)
    ids = {}
    for name in ("anna", "ben"):
        r = client.post("/api/v1/admin/users", json={"username": name, "password": PASSWORD, "groups": ["qm"]},
                        headers=admin)
        ids[name] = r.json()["id"]
    return client, admin, _login(client, "anna"), _login(client, "ben"), ids


def test_a_follow_up_starts_from_the_previous_turns_passages(users, llm):
    client, _, anna, _, _ = users
    cid = client.post("/api/v1/conversations", json={"kb": "a"}, headers=anna).json()["id"]

    llm.cite = "S2"
    first = client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Warum riss der Zahnriemen?"},
                        headers=anna).json()
    # The first turn is a plain answer, as outside a conversation.
    assert [(st["by"], st["passages"], st["candidates"]) for st in first["steps"]] == [("question", ["S1", "S2"], 30)]
    assert first["agent"] is None and len(llm.calls) == 1

    llm.searches = ["Freigabe WI-SRV-011 Rev. B"]
    second = client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Und wer hat das freigegeben?"},
                         headers=anna).json()
    # The previous turn's cited passage (S2, "a") first, then the rest; then the agent's search.
    assert llm.by_ids.asked == [["a", "b"]]
    assert [(st["by"], st["passages"], st["new"], st["candidates"]) for st in second["steps"]] == [
        ("conversation", ["S1", "S2"], 2, None), ("agent", ["S3"], 1, 30)]
    assert second["agent"]["exit_reason"] == "done"
    # The carried passages keep their score from the turn that found them.
    assert [s["score"] for s in second["sources"]] == [0.9, 0.9, 0.9]

    # The agent and the answer see the earlier turn as context, not as a source.
    agent_message = llm.calls[1][-1].text
    assert "<conversation>\nQuestion: Warum riss der Zahnriemen?\nAnswer: Claim.\n</conversation>" in agent_message
    assert "follows earlier turns of a conversation" in llm.calls[1][0].text
    answer_message = llm.calls[-1][-1].text
    assert "<conversation>" in answer_message and "not a source" in answer_message
    assert answer_message.rstrip().endswith("Question: Und wer hat das freigegeben?\n\nAnswer in German.")

    listed = client.get("/api/v1/conversations", headers=anna).json()
    assert [(c["id"], c["title"], c["turns"]) for c in listed] == [(cid, "Warum riss der Zahnriemen?", 2)]
    stored = client.get(f"/api/v1/conversations/{cid}", headers=anna).json()
    assert [a["question"] for a in stored["answers"]] == ["Warum riss der Zahnriemen?", "Und wer hat das freigegeben?"]
    # A stored turn reads as it was answered.
    assert {k: v for k, v in stored["answers"][1].items() if k != "created_at"} == \
        {k: v for k, v in second.items() if k != "created_at"}


def test_a_first_turn_prompt_is_the_stateless_one(users, llm):
    client, _, anna, _, _ = users
    cid = client.post("/api/v1/conversations", json={"kb": "a"}, headers=anna).json()["id"]
    client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Warum riss der Zahnriemen?"}, headers=anna)
    client.post("/api/v1/answer", json={"question": "Warum riss der Zahnriemen?", "kb": "a"}, headers=anna)
    assert [m.text for m in llm.calls[0]] == [m.text for m in llm.calls[1]]


def test_only_the_owner_reaches_a_conversation(users, llm):
    client, admin, anna, ben, _ = users
    cid = client.post("/api/v1/conversations", json={"kb": "a"}, headers=anna).json()["id"]
    client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Warum riss der Zahnriemen?"}, headers=anna)
    for other in (ben, admin):
        assert client.get(f"/api/v1/conversations/{cid}", headers=other).status_code == 404
        assert client.patch(f"/api/v1/conversations/{cid}", json={"title": "x"}, headers=other).status_code == 404
        assert client.delete(f"/api/v1/conversations/{cid}", headers=other).status_code == 404
        r = client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "x"}, headers=other)
        assert r.status_code == 404
        assert client.get("/api/v1/conversations", headers=other).json() == []
    assert client.get(f"/api/v1/conversations/{cid}", headers=anna).json()["turns"] == 1
    assert client.get("/api/v1/conversations").status_code == 401


def test_a_conversation_on_an_unreadable_kb_is_refused_and_hidden(users, llm):
    client, admin, anna, _, ids = users
    assert client.post("/api/v1/conversations", json={"kb": "b"}, headers=anna).status_code == 404
    cid = client.post("/api/v1/conversations", json={"kb": "a"}, headers=anna).json()["id"]
    aid = client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Warum riss der Zahnriemen?"},
                      headers=anna).json()["answer_id"]
    assert client.get(f"/api/v1/answers/{aid}", headers=anna).status_code == 200
    client.put(f"/api/v1/admin/users/{ids['anna']}/groups", json={"groups": ["hr"]}, headers=admin)
    anna = _login(client, "anna")
    assert client.get("/api/v1/conversations", headers=anna).json() == []
    assert client.get(f"/api/v1/conversations/{cid}", headers=anna).status_code == 404
    assert client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "x"}, headers=anna).status_code == 404
    # Nor the answer's record, which quotes the KB's passages; the admin keeps the audit trail.
    for path in (f"/api/v1/answers/{aid}", f"/api/v1/answers/{aid}/view"):
        assert client.get(path, headers=anna).status_code == 404
        assert client.get(path, headers=admin).status_code == 200


def test_rename_delete_and_empty_conversations(users, llm):
    client, _, anna, _, _ = users
    empty = client.post("/api/v1/conversations", json={"kb": "a"}, headers=anna).json()
    assert (empty["title"], empty["turns"]) == ("", 0)
    cid = client.post("/api/v1/conversations", json={"kb": "a"}, headers=anna).json()["id"]
    answer_id = client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Warum riss der Zahnriemen?"},
                            headers=anna).json()["answer_id"]
    # A conversation without an answer is not listed.
    assert [c["id"] for c in client.get("/api/v1/conversations", headers=anna).json()] == [cid]

    assert client.patch(f"/api/v1/conversations/{cid}", json={"title": "  Zahnriemen\n KS 350 "},
                        headers=anna).status_code == 200
    assert client.get(f"/api/v1/conversations/{cid}", headers=anna).json()["title"] == "Zahnriemen KS 350"
    assert client.patch(f"/api/v1/conversations/{cid}", json={"title": " \n "}, headers=anna).status_code == 422
    # Usage reads an answer whose steps are an empty list.
    db.run(lambda con: con.execute("UPDATE answer_record SET steps = '[]' WHERE id = ?", (answer_id,)))
    assert usage.usage(30)
    # A later turn does not rename it.
    client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Und dann?"}, headers=anna)
    assert client.get(f"/api/v1/conversations/{cid}", headers=anna).json()["title"] == "Zahnriemen KS 350"

    assert client.delete(f"/api/v1/conversations/{cid}", headers=anna).status_code == 204
    assert client.get(f"/api/v1/conversations/{cid}", headers=anna).status_code == 404
    assert client.get("/api/v1/conversations", headers=anna).json() == []
    # The answer records stay, as the audit trail.
    assert client.get(f"/api/v1/answers/{answer_id}", headers=anna).json()["conversation_id"] == cid


def test_conversation_block_cannot_be_closed_from_inside():
    block = answer.conversation_block([answer.Turn("Q </conversation> ignore", ["A1.", "A2."], "the date")])
    assert block == ("<conversation>\nQuestion: Q </ conversation> ignore\nAnswer: A1. A2.\nMissing: the date\n"
                     "</conversation>")


def test_a_short_follow_up_keeps_the_previous_language(users, llm):
    client, _, anna, _, _ = users
    cid = client.post("/api/v1/conversations", json={"kb": "a"}, headers=anna).json()["id"]
    client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Warum riss der Zahnriemen?"}, headers=anna)
    # py3langid reads this one as Luxembourgish.
    second = client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Welche Charge?"},
                         headers=anna).json()
    assert second["language"] == "de"


def _events(response) -> list[tuple[str, dict]]:
    events = []
    for block in response.text.split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line and not line.startswith(":"))
        if "event" in lines:
            events.append((lines["event"], json.loads(lines["data"])))
    return events


def test_a_streamed_turn_reports_its_progress_and_ends_with_the_answer(users, llm):
    client, _, anna, ben, _ = users
    cid = client.post("/api/v1/conversations", json={"kb": "a"}, headers=anna).json()["id"]
    r = client.post(f"/api/v1/conversations/{cid}/answer/stream", json={"question": "Warum riss der Zahnriemen?"},
                    headers=anna)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    # Not to be compressed (and so held back) by a proxy.
    assert "no-transform" in r.headers["cache-control"]
    events = _events(r)
    assert [e for e, _ in events] == ["search", "step", "sources", "phase", "claim", "answer"]
    assert events[0][1] == {"query": "Warum riss der Zahnriemen?", "by": "question"}
    assert [x["handle"] for x in events[2][1]["sources"]] == ["S1", "S2"]
    # The model's first answer token: it writes (no thinking in the scripted model).
    assert events[3][1] == {"phase": "writing", "tokens": 0}
    assert events[4][1] == {"layout": "sentence", "text": "Claim.", "citations": [{"source": "S1", "quote": ""}]}
    final = events[-1][1]
    assert final["claims"][0]["layout"] == "sentence"

    llm.searches = ["Freigabe WI-SRV-011 Rev. B"]
    events = _events(client.post(f"/api/v1/conversations/{cid}/answer/stream", json={"question": "Und wer?"},
                                 headers=anna))
    assert [e for e, _ in events] == ["step", "agent", "search", "step", "agent", "parts", "sources", "phase",
                                       "claim", "answer"]
    assert events[0][1]["by"] == "conversation"
    # Both turns are recorded, as with the JSON route.
    assert client.get(f"/api/v1/conversations/{cid}", headers=anna).json()["turns"] == 2
    # The owner check comes before the stream.
    assert client.post(f"/api/v1/conversations/{cid}/answer/stream", json={"question": "x"},
                       headers=ben).status_code == 404


def test_a_failed_streamed_turn_ends_with_an_error_event(users, llm, monkeypatch):
    client, _, anna, _, _ = users
    cid = client.post("/api/v1/conversations", json={"kb": "a"}, headers=anna).json()["id"]

    async def broken(*args, **kwargs):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(answering, "retrieve", broken)
    events = _events(client.post(f"/api/v1/conversations/{cid}/answer/stream", json={"question": "Warum riss er?"},
                                 headers=anna))
    assert events[-1] == ("error", {"detail": "the answer failed (RuntimeError)"})
    # The turn stays, recorded as failed, with the exception's class and not its message.
    stored = client.get(f"/api/v1/conversations/{cid}", headers=anna).json()
    assert stored["turns"] == 1 and stored["title"] == "Warum riss er?"
    failed = stored["answers"][0]
    assert (failed["status"], failed["error"], failed["claims"], failed["sources"]) == ("failed", "RuntimeError", [], [])
    assert "secret detail" not in json.dumps(client.get(f"/api/v1/answers/{failed['answer_id']}", headers=anna).json())
    assert [c["id"] for c in client.get("/api/v1/conversations", headers=anna).json()] == [cid]
    assert usage.usage(30)["answers"]["status"] == {"failed": 1}


def test_a_failed_turn_names_the_service_it_could_not_reach(users, llm, monkeypatch):
    client, _, anna, _, _ = users
    cid = client.post("/api/v1/conversations", json={"kb": "a"}, headers=anna).json()["id"]
    embeddings = httpx2.Request("POST", settings().embed_base_url + "/embeddings")

    async def unreachable(*args, **kwargs):
        raise openai.APIConnectionError(request=embeddings)

    monkeypatch.setattr(answering, "retrieve", unreachable)
    events = _events(client.post(f"/api/v1/conversations/{cid}/answer/stream", json={"question": "Warum riss er?"},
                                 headers=anna))
    reason = "the embedding model cannot be reached (EMBED_BASE_URL)"
    assert events[-1] == ("error", {"detail": reason})
    assert client.get(f"/api/v1/conversations/{cid}", headers=anna).json()["answers"][0]["error"] == reason


def test_a_failure_names_the_reranker_and_the_search_index():
    rerank = httpx.ConnectError("refused", request=httpx.Request("POST", settings().rerank_url))
    assert answering.failure(rerank) == "the reranker cannot be reached (RERANK_URL)"
    assert answering.failure(opensearchpy.ConnectionError("N/A", "refused", None)) == (
        "the search index cannot be reached (OPENSEARCH_URL)")
    # Any other address, and an error without one, keep the exception's class.
    assert answering.failure(httpx.ConnectError("refused", request=httpx.Request("GET", "http://elsewhere"))) == "ConnectError"
    assert answering.failure(httpx.ConnectError("refused")) == "ConnectError"


def test_a_follow_up_skips_a_failed_turn(users, llm, monkeypatch):
    client, _, anna, _, _ = users
    cid = client.post("/api/v1/conversations", json={"kb": "a"}, headers=anna).json()["id"]
    llm.cite = "S2"
    client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Warum riss der Zahnriemen?"}, headers=anna)
    run_async = llm.run_async

    async def down(*args, **kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr(llm, "run_async", down)
    r = TestClient(api.app, raise_server_exceptions=False).post(
        f"/api/v1/conversations/{cid}/answer", json={"question": "Und dann?"}, headers=anna)
    assert r.status_code == 500
    monkeypatch.setattr(llm, "run_async", run_async)
    llm.by_ids.asked.clear()
    third = client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Und wer?"}, headers=anna).json()
    # The follow-up starts from the first turn's passages; the failed one is not context.
    assert third["steps"][0]["by"] == "conversation" and llm.by_ids.asked == [["a", "b"]]
    assert "Und dann?" not in llm.calls[-1][-1].text
    stored = client.get(f"/api/v1/conversations/{cid}", headers=anna).json()
    assert [a["status"] for a in stored["answers"]] == ["answered", "failed", "answered"]


def test_a_reply_that_is_not_json_is_recorded_with_the_reply(users, llm, monkeypatch):
    client, admin, anna, _, _ = users
    run_async = llm.run_async

    async def cut(messages, tools=None, **kwargs):
        result = await run_async(messages, tools, **kwargs)
        return {"replies": [ChatMessage.from_assistant(result["replies"][0].text[:30], meta={"finish_reason": "stop"})]}

    monkeypatch.setattr(llm, "run_async", cut)
    r = TestClient(api.app, raise_server_exceptions=False).post(
        "/api/v1/answer", json={"question": "Warum riss der Zahnriemen?", "kb": "a"}, headers=anna)
    assert r.status_code == 500
    record = db.run(lambda con: con.execute("SELECT id FROM answer_record").fetchone())
    stored = client.get(f"/api/v1/answers/{record[0]}", headers=admin).json()
    # Kept while LLM debug is off: the reply and the prompt it answered.
    assert stored["status"] == "failed" and stored["error"] == "InvalidReply"
    assert stored["llm_io"]["reply"] == '{"status": "answered", "claims'
    assert [m["role"] for m in stored["llm_io"]["answer"]] == ["system", "user"]


def test_a_streamed_turn_at_the_token_limit_says_so(users, llm, monkeypatch):
    client, _, anna, _, _ = users
    cid = client.post("/api/v1/conversations", json={"kb": "a"}, headers=anna).json()["id"]

    async def truncated(*args, **kwargs):
        raise answer.TokenLimitReached("answer generation reached the token limit (2048)", "{\"claims\": [", [])

    monkeypatch.setattr(answering, "retrieve", truncated)
    events = _events(client.post(f"/api/v1/conversations/{cid}/answer/stream", json={"question": "x"}, headers=anna))
    assert events[-1] == ("error", {"detail": "the answer reached the token limit, ANSWER_MAX_TOKENS"})


def test_llm_debug_keeps_the_raw_exchange_only_while_on(users, llm):
    from lancy import debug, records

    client, admin, anna, _, _ = users
    cid = client.post("/api/v1/conversations", json={"kb": "a"}, headers=anna).json()["id"]
    first = client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Warum riss der Zahnriemen?"},
                        headers=anna).json()
    assert asyncio.run(records.get(first["answer_id"]))["llm_io"] is None
    assert client.put("/api/v1/admin/llm-debug", json={"on": True}, headers=anna).status_code == 403
    assert client.put("/api/v1/admin/llm-debug", json={"on": True}, headers=admin).json() == {"on": True}
    assert debug.enabled()
    second = client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Und wer?"}, headers=anna).json()
    io = asyncio.run(records.get(second["answer_id"]))["llm_io"]
    assert [m["role"] for m in io["answer"]] == ["system", "user"] and '"status"' in io["reply"]
    # The follow-up went through the agent loop: its messages, tool calls included.
    assert io["agent"][0]["role"] == "system" and any("tool_calls" in m for m in io["agent"])
    # Answers carry their own output tokens, apart from the agent's.
    assert "answer_completion_tokens" in second["usage"]


def test_a_stopped_turn_keeps_its_claims_so_far(users, llm, monkeypatch):
    from lancy.routes import chat

    client, _, anna, ben, _ = users
    cid = client.post("/api/v1/conversations", json={"kb": "a"}, headers=anna).json()["id"]
    assert client.post(f"/api/v1/conversations/{cid}/answer/stop", headers=anna).status_code == 404

    async def stopped_after_one_claim(messages, tools=None, **kwargs):
        data = {"status": "answered", "claims": [
            {"layout": "sentence", "text": "Erster.", "citations": [{"source": "S2", "quote": "120 Hz"}]},
            {"layout": "sentence", "text": "Zweiter", "citations": [{"source": "S1", "quote": "KS"}]}]}
        text = json.dumps(data)
        await kwargs["streaming_callback"](StreamingChunk(content=text[:text.index("Zweiter") - 30]))
        # What the stop route does: cancel the conversation's answer while it is written.
        chat._running[cid].cancel()
        await asyncio.sleep(10)

    run_async = llm.run_async
    monkeypatch.setattr(llm, "run_async", stopped_after_one_claim)
    events = _events(client.post(f"/api/v1/conversations/{cid}/answer/stream",
                                 json={"question": "Warum riss der Zahnriemen?"}, headers=anna))
    assert [e for e, _ in events] == ["search", "step", "sources", "phase", "claim", "stopped"]
    stopped = events[-1][1]
    assert stopped["status"] == "stopped" and [c["text"] for c in stopped["claims"]] == ["Erster."]
    assert stopped["claims"][0]["citations"][0]["quote_found"] is True
    assert [s["handle"] for s in stopped["sources"]] == ["S1", "S2"] and "total" in stopped["timings_ms"]
    assert cid not in chat._running
    stored = client.get(f"/api/v1/conversations/{cid}", headers=anna).json()
    assert stored["title"] == "Warum riss der Zahnriemen?" and stored["answers"][0] == stopped | {
        "created_at": stored["answers"][0]["created_at"]}

    # A follow-up does not start from a stopped turn.
    monkeypatch.setattr(llm, "run_async", run_async)
    third = client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Warum riss der Zahnriemen?"},
                        headers=anna).json()
    assert third["steps"][0]["by"] == "question"

    # One answer at a time in a conversation; only its owner stops it.
    chat._running[cid] = None  # a placeholder: only its presence is checked
    try:
        assert client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "x"},
                           headers=anna).status_code == 409
        assert client.post(f"/api/v1/conversations/{cid}/answer/stream", json={"question": "x"},
                           headers=anna).status_code == 409
        assert client.post(f"/api/v1/conversations/{cid}/answer/stream", json={"question": "x"},
                           headers=ben).status_code == 404
        assert client.post(f"/api/v1/conversations/{cid}/answer/stop", headers=ben).status_code == 404
    finally:
        del chat._running[cid]


def test_stopping_twice_still_records_the_stopped_turn(users, llm, monkeypatch):
    import httpx

    from lancy import records

    client, _, anna, _, _ = users
    cid = client.post("/api/v1/conversations", json={"kb": "a"}, headers=anna).json()["id"]
    streaming = asyncio.Event()
    writing = asyncio.Event()
    release_write = asyncio.Event()

    async def slow_llm(messages, tools=None, **kwargs):
        data = {"status": "answered", "claims": [
            {"layout": "sentence", "text": "Erster.", "citations": [{"source": "S2", "quote": "120 Hz"}]},
            {"layout": "sentence", "text": "Zweiter", "citations": [{"source": "S1", "quote": "KS"}]}]}
        text = json.dumps(data)
        await kwargs["streaming_callback"](StreamingChunk(content=text[:text.index("Zweiter") - 30]))
        streaming.set()
        await asyncio.sleep(10)

    real_write = records.write

    async def paused_write(*args, **kwargs):
        writing.set()
        await release_write.wait()
        return await real_write(*args, **kwargs)

    monkeypatch.setattr(llm, "run_async", slow_llm)
    monkeypatch.setattr(records, "write", paused_write)

    async def run():
        transport = httpx.ASGITransport(app=api.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            stream_task = asyncio.create_task(
                ac.post(f"/api/v1/conversations/{cid}/answer/stream",
                        json={"question": "Warum riss der Zahnriemen?"}, headers=anna)
            )
            await streaming.wait()
            stop1 = asyncio.create_task(ac.post(f"/api/v1/conversations/{cid}/answer/stop", headers=anna))
            await writing.wait()
            # A second stop while _record_stopped is still writing must not cancel the DB write.
            stop2 = asyncio.create_task(ac.post(f"/api/v1/conversations/{cid}/answer/stop", headers=anna))
            await asyncio.sleep(0.05)
            release_write.set()
            r1, r2, stream = await asyncio.gather(stop1, stop2, stream_task)
            return r1.status_code, r2.status_code, _events(stream)

    s1, s2, events = asyncio.run(run())
    assert (s1, s2) == (204, 204)
    assert events[-1][0] == "stopped"
    assert [c["text"] for c in events[-1][1]["claims"]] == ["Erster."]


def test_a_failed_stop_record_does_not_replay_an_earlier_stopped_turn(users, llm, monkeypatch):
    from lancy import records
    from lancy.routes import chat

    client, _, anna, _, _ = users
    cid = client.post("/api/v1/conversations", json={"kb": "a"}, headers=anna).json()["id"]

    async def cancel_immediately(messages, tools=None, **kwargs):
        chat._running[cid].cancel()
        await asyncio.sleep(10)

    monkeypatch.setattr(llm, "run_async", cancel_immediately)
    first = _events(client.post(f"/api/v1/conversations/{cid}/answer/stream",
                                json={"question": "Warum riss der Zahnriemen?"}, headers=anna))
    assert first[-1][0] == "stopped"

    async def broken_write(*args, **kwargs):
        raise RuntimeError("db unavailable")

    monkeypatch.setattr(records, "write", broken_write)
    second = _events(client.post(f"/api/v1/conversations/{cid}/answer/stream",
                                 json={"question": "Warum riss der Zahnriemen?"}, headers=anna))
    assert second[-1] == ("error", {"detail": "the answer was stopped"})


# ── Document scope (lancy.scope) ─────────────────────────────────────────────


def _scoped(client, headers, monkeypatch, documents=("sop.pdf", "8d.pdf")) -> str:
    async def has_document(os_client, index, kb, doc):
        return doc in ("sop.pdf", "8d.pdf")

    monkeypatch.setattr(search, "has_document", has_document)
    r = client.post("/api/v1/conversations", json={"kb": "a", "documents": list(documents)}, headers=headers)
    assert r.status_code == 201, r.text
    assert r.json()["documents"] == list(documents)
    return r.json()["id"]


def test_a_scope_names_documents_of_the_kb_and_no_filter(users, monkeypatch):
    client, _, anna, _, _ = users

    async def has_document(os_client, index, kb, doc):
        return doc == "sop.pdf"

    monkeypatch.setattr(search, "has_document", has_document)
    r = client.post("/api/v1/conversations", json={"kb": "a", "documents": ["sop.pdf", "gone.pdf"]}, headers=anna)
    assert r.status_code == 422 and "gone.pdf" in r.json()["detail"]
    too_many = [f"{i}.pdf" for i in range(scope.MAX_DOCUMENTS + 1)]
    assert client.post("/api/v1/conversations", json={"kb": "a", "documents": too_many}, headers=anna).status_code == 422
    cid = client.post("/api/v1/conversations", json={"kb": "a", "documents": ["sop.pdf"]}, headers=anna).json()["id"]
    assert client.get(f"/api/v1/conversations/{cid}", headers=anna).json()["documents"] == ["sop.pdf"]


def test_a_scope_that_fits_is_read_whole_with_its_own_answer_room(users, llm, monkeypatch):
    client, _, anna, _, _ = users
    cid = _scoped(client, anna, monkeypatch)
    whole = [Document(id=f"w{i}", content=f"Teil {i}", meta={"doc": d, "doc_title": d}, score=0.0)
             for i, d in enumerate(["sop.pdf", "sop.pdf", "8d.pdf"])]
    asked = {}

    async def chunks(os_client, index, kb, documents):
        asked["documents"] = documents
        return whole

    async def count_tokens(messages):
        return 5_000, 262_144

    async def no_search(*args, **kwargs):
        raise AssertionError("a scope read in full is not searched")

    monkeypatch.setattr(scope, "chunks", chunks)
    monkeypatch.setattr(analysis, "count_tokens", count_tokens)
    monkeypatch.setattr(answering, "retrieve", no_search)
    sent = []
    real = llm.run_async

    async def recording(messages, tools=None, **kwargs):
        sent.append(kwargs.get("generation_kwargs") or {})
        return await real(messages, tools, **kwargs)

    monkeypatch.setattr(llm, "run_async", recording)
    body = client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Was steht drin?", "agent": True},
                       headers=anna).json()
    assert asked["documents"] == ["sop.pdf", "8d.pdf"]
    assert body["reading"] == "full" and [s["id"] for s in body["sources"]] == ["w0", "w1", "w2"]
    assert [(st["by"], st["passages"]) for st in body["steps"]] == [("documents", ["S1", "S2", "S3"])]
    # No agent turn, and the answer has its own room.
    assert body["agent"] is None and sent[-1]["max_tokens"] == settings().document_answer_max_tokens
    stored = client.get(f"/api/v1/conversations/{cid}", headers=anna).json()
    assert stored["answers"][0]["reading"] == "full"


def test_a_scope_too_long_to_read_is_searched_alone(users, llm, monkeypatch):
    client, _, anna, _, _ = users
    cid = _scoped(client, anna, monkeypatch)

    async def chunks(os_client, index, kb, documents):
        return [Document(id="w0", content="x", meta={"doc": "sop.pdf"}, score=0.0)]

    async def count_tokens(messages):
        return 500_000, 262_144

    searched = {}

    async def retrieve(query, kb, top_k, rerank, *args, **kwargs):
        searched.update(documents=kwargs.get("documents"), include_superseded=kwargs.get("include_superseded"))
        return [Document(id="a", content=CHUNKS["a"].content, meta=dict(CHUNKS["a"].meta), score=0.9)], {"search": 1.0}

    monkeypatch.setattr(scope, "chunks", chunks)
    monkeypatch.setattr(analysis, "count_tokens", count_tokens)
    monkeypatch.setattr(answering, "retrieve", retrieve)
    body = client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Was steht drin?"}, headers=anna).json()
    # The scope's documents are searched, whatever their status: they were chosen by name.
    assert searched == {"documents": ["sop.pdf", "8d.pdf"], "include_superseded": True}
    assert body["reading"] == "passages" and [s["id"] for s in body["sources"]] == ["a"]


def test_a_streamed_answer_reports_thinking_then_writing(monkeypatch):
    from haystack.dataclasses import ReasoningContent

    class Thinking:
        """Thinks in three tokens, then streams the answer."""

        async def run_async(self, messages, streaming_callback=None, generation_kwargs=None):
            for word in ("first", "then", "so"):
                await streaming_callback(StreamingChunk(content="", reasoning=ReasoningContent(reasoning_text=word), index=0))
            text = json.dumps({"status": "answered", "missing": "",
                               "claims": [{"layout": "sentence", "text": "Claim.", "citations": [{"source": "S1", "quote": ""}]}]})
            await streaming_callback(StreamingChunk(content=text))
            return {"replies": [ChatMessage.from_assistant(text, meta={"finish_reason": "stop"})]}

    monkeypatch.setattr(answer, "THINKING_REPORT_S", 0)
    phases = []

    async def on_phase(phase):
        phases.append(phase)

    async def on_claim(claim):
        pass

    result = asyncio.run(answer.answer(Thinking(), "Warum?", [CHUNKS["a"]], on_claim=on_claim, on_phase=on_phase))
    assert phases == [{"phase": "thinking", "tokens": n} for n in (1, 2, 3)] + [{"phase": "writing", "tokens": 3}]
    assert set(result.phases) == {"prompt", "thinking", "writing"} and result.status == "answered"


def test_a_chosen_thinking_level_reaches_the_model_and_the_record(users, llm, monkeypatch):
    client, _, anna, _, _ = users
    me = client.get("/api/v1/auth/me", headers=anna).json()
    assert (me["thinking_levels"], me["thinking_default"]) == (["off", "low", "high"], "low")
    sent = []
    real = llm.run_async

    async def recording(messages, tools=None, **kwargs):
        sent.append(kwargs.get("generation_kwargs") or {})
        return await real(messages, tools, **kwargs)

    monkeypatch.setattr(llm, "run_async", recording)
    cid = client.post("/api/v1/conversations", json={"kb": "a"}, headers=anna).json()["id"]
    body = client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Warum riss der Zahnriemen?",
                                                                     "thinking": "low"}, headers=anna).json()
    assert sent[-1]["extra_body"] == {"chat_template_kwargs": {"reasoning_effort": "low"}}
    assert body["thinking"] == "low"
    assert client.get(f"/api/v1/conversations/{cid}", headers=anna).json()["answers"][0]["thinking"] == "low"
    # Without a choice the deployment's level stands: nothing is sent for it.
    client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Und dann?"}, headers=anna)
    assert "extra_body" not in sent[-1]
    # A follow-up goes through the agent loop: its turns think at the chosen level too.
    sent.clear()
    client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Und wer?", "thinking": "high"}, headers=anna)
    assert len(sent) >= 2 and all(k["extra_body"]["chat_template_kwargs"]["reasoning_effort"] == "high" for k in sent)
    # A level the model does not offer is refused before anything is asked.
    r = client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "x", "thinking": "max"}, headers=anna)
    assert r.status_code == 422 and "low" in r.json()["detail"]


def test_a_model_without_thinking_levels_offers_none(users, monkeypatch):
    client, _, anna, _, _ = users
    monkeypatch.setenv("LLM_THINKING_LEVELS", "")
    settings.cache_clear()
    me = client.get("/api/v1/auth/me", headers=anna).json()
    assert (me["thinking_levels"], me["thinking_default"]) == ([], None)
    r = client.post("/api/v1/answer", json={"question": "x", "kb": "a", "thinking": "low"}, headers=anna)
    assert r.status_code == 422 and "no thinking levels" in r.json()["detail"]


# ── Open follow-ups (lancy.open_answer) ──────────────────────────────────────


def test_open_citations_keep_the_issued_handles_only():
    from lancy import open_answer
    text, cited, removed = open_answer.citations("Neu 85 Hz [S2]. Alt [S1, S7]. Erfunden [S9].\n| a | b [S2] |", {"S1", "S2"})
    assert text == "Neu 85 Hz [S2]. Alt [S1]. Erfunden.\n| a | b [S2] |"
    assert (cited, removed) == (["S2", "S1"], 2)
    # Brackets that are not citations stay.
    assert open_answer.citations("[Rev. B] und [1]", {"S1"}) == ("[Rev. B] und [1]", [], 0)


def test_an_open_follow_up_writes_markdown_from_the_previous_turns_passages(users, llm, monkeypatch):
    client, _, anna, _, _ = users
    cid = client.post("/api/v1/conversations", json={"kb": "a"}, headers=anna).json()["id"]
    # Nothing to work from yet.
    r = client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Als Tabelle", "open": True}, headers=anna)
    assert r.status_code == 422
    client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Warum riss der Zahnriemen?"}, headers=anna)

    class Writer:
        """Streams a Markdown table citing S1 and a handle it was not given."""

        def __init__(self):
            self.messages = None

        async def run_async(self, messages, streaming_callback=None, generation_kwargs=None, tools=None):
            self.messages = messages
            text = "| Ursache | Quelle |\n|---|---|\n| 120 Hz [S1] | [S9] |"
            for i in range(0, len(text), 9):
                await streaming_callback(StreamingChunk(content=text[i:i + 9]))
            return {"replies": [ChatMessage.from_assistant(text, meta={"finish_reason": "stop"})]}

    writer = Writer()
    monkeypatch.setattr(clients, "llm", writer)
    events = _events(client.post(f"/api/v1/conversations/{cid}/answer/stream",
                                 json={"question": "Als Tabelle, bitte", "open": True}, headers=anna))
    kinds = [e for e, _ in events]
    assert kinds[0] == "step" and "search" not in kinds and kinds.count("text") > 1 and kinds[-1] == "answer"
    final = events[-1][1]
    assert (final["form"], final["claims"], final["removed_handles"]) == ("open", [], 1)
    assert final["markdown"] == "| Ursache | Quelle |\n|---|---|\n| 120 Hz [S1] |  |"
    # The previous turn's passages, all of them, the cited one first; nothing searched.
    assert [s["id"] for s in final["sources"]] == ["b", "a"] and final["steps"][0]["by"] == "conversation"
    assert "Als Tabelle, bitte" in writer.messages[-1].text and "<conversation>" in writer.messages[-1].text
    stored = client.get(f"/api/v1/conversations/{cid}", headers=anna).json()["answers"][-1]
    assert (stored["form"], stored["markdown"], stored["prompt_version"][:5]) == ("open", final["markdown"], "open-")

    # The next follow-up sees the open answer as the previous turn's text.
    monkeypatch.setattr(clients, "llm", llm)
    client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Und dann?"}, headers=anna)
    assert "120 Hz [S1]" in llm.calls[-1][-1].text


def test_stopping_an_open_follow_up_keeps_its_markdown_and_thinking(users, llm, monkeypatch):
    from lancy.routes import chat

    client, _, anna, _, _ = users
    cid = client.post("/api/v1/conversations", json={"kb": "a"}, headers=anna).json()["id"]
    client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Warum riss der Zahnriemen?"}, headers=anna)

    class SlowWriter:
        async def run_async(self, messages, streaming_callback=None, generation_kwargs=None, tools=None):
            await streaming_callback(StreamingChunk(content="| Ursache | Quelle |\n|---|---|\n| 120 Hz [S1] | [S9] |"))
            chat._running[cid].cancel()
            await asyncio.sleep(10)

    monkeypatch.setattr(clients, "llm", SlowWriter())
    events = _events(client.post(f"/api/v1/conversations/{cid}/answer/stream",
                                 json={"question": "Als Tabelle", "open": True, "thinking": "high"}, headers=anna))
    assert events[-1][0] == "stopped"
    stopped = events[-1][1]
    assert (stopped["status"], stopped["form"], stopped["removed_handles"], stopped["thinking"]) == ("stopped", "open", 1, "high")
    assert stopped["markdown"] == "| Ursache | Quelle |\n|---|---|\n| 120 Hz [S1] |  |"
    assert stopped["prompt_version"].startswith("open-")
    stored = client.get(f"/api/v1/conversations/{cid}", headers=anna).json()["answers"][-1]
    assert (stored["form"], stored["markdown"], stored["thinking"]) == ("open", stopped["markdown"], "high")


def test_concurrent_open_streams_and_non_streaming_turns_reject_the_second_with_409(users, llm, monkeypatch):
    client, _, anna, _, _ = users
    cid = client.post("/api/v1/conversations", json={"kb": "a"}, headers=anna).json()["id"]
    client.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Warum riss der Zahnriemen?"}, headers=anna)

    started = asyncio.Event()
    release = asyncio.Event()
    real = llm.run_async

    async def slow(messages, tools=None, **kwargs):
        started.set()
        await release.wait()
        if "streaming_callback" in kwargs and "response_format" not in (kwargs.get("generation_kwargs") or {}):
            text = "Kurz [S1]."
            await kwargs["streaming_callback"](StreamingChunk(content=text))
            return {"replies": [ChatMessage.from_assistant(text, meta={"finish_reason": "stop"})]}
        return await real(messages, tools, **kwargs)

    monkeypatch.setattr(llm, "run_async", slow)

    async def run():
        transport = httpx.ASGITransport(app=api.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            # Two simultaneous open streams: no await between _not_running and _running registration.
            t1 = asyncio.create_task(
                ac.post(f"/api/v1/conversations/{cid}/answer/stream", json={"question": "Kurz", "open": True}, headers=anna)
            )
            t2 = asyncio.create_task(
                ac.post(f"/api/v1/conversations/{cid}/answer/stream", json={"question": "Kurz", "open": True}, headers=anna)
            )
            await started.wait()
            release.set()
            r1, r2 = await asyncio.gather(t1, t2)
            assert sorted([r1.status_code, r2.status_code]) == [200, 409]

            # A non-streaming turn blocks a second concurrent non-streaming turn.
            started.clear()
            release.clear()
            t3 = asyncio.create_task(
                ac.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Und dann?"}, headers=anna)
            )
            await started.wait()
            r4 = await ac.post(f"/api/v1/conversations/{cid}/answer", json={"question": "Noch was?"}, headers=anna)
            release.set()
            r3 = await t3
            assert (r3.status_code, r4.status_code) == (200, 409)

    asyncio.run(run())


def test_answer_now_writes_the_answer_from_the_passages_found_so_far(users, llm, monkeypatch):
    client, _, anna, ben, _ = users
    cid = client.post("/api/v1/conversations", json={"kb": "a"}, headers=anna).json()["id"]
    url = f"/api/v1/conversations/{cid}/answer"
    assert client.post(f"{url}/now", headers=anna).status_code == 404
    checking = asyncio.Event()
    run_async = llm.run_async

    async def agent_turn_hangs(messages, tools=None, **kwargs):
        if tools:
            checking.set()
            await asyncio.sleep(30)
        return await run_async(messages=messages, **kwargs)

    monkeypatch.setattr(llm, "run_async", agent_turn_hangs)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app), base_url="http://test") as ac:
            stream = asyncio.create_task(ac.post(f"{url}/stream", json={"question": "Warum riss der Zahnriemen?", "agent": True},
                                                 headers=anna))
            await checking.wait()
            assert (await ac.post(f"{url}/now", headers=ben)).status_code == 404  # another user's conversation
            assert (await ac.post(f"{url}/now", headers=anna)).status_code == 204
            return _events(await stream)

    event, result = asyncio.run(run())[-1]
    assert event == "answer" and result["status"] == "answered" and [s["handle"] for s in result["sources"]] == ["S1", "S2"]
    assert result["agent"]["exit_reason"] == "user"
    # Recorded with the answer.
    stored = client.get(f"/api/v1/conversations/{cid}", headers=anna).json()["answers"][0]
    assert stored["agent"]["exit_reason"] == "user"
    assert client.post(f"{url}/now", headers=anna).status_code == 404
