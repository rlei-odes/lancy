"""Batch analysis (lancy.analysis, lancy.batch): the answer schema, a job's
course through the runner, and who may see and start jobs. Offline: the
analysis of a document is scripted, so no model or index is reached."""

import asyncio
import csv
import io
import json
import zipfile
from unittest.mock import ANY

import pytest
from fastapi.testclient import TestClient

from lancy import analysis, api, auth, batch, tokens
from lancy.analysis import Analysis, Question

PASSWORD = "correct horse battery"

QUESTIONS = [Question(question="Which machine?"), Question(question="Closed?", type="boolean"),
             Question(question="How many?", type="number"), Question(question="State?", type="choice", choices=["open", "closed"])]


def test_every_answer_may_be_null_and_choices_are_closed():
    s = analysis.schema(QUESTIONS)
    assert s["required"] == ["q1", "q2", "q3", "q4"] and s["additionalProperties"] is False
    assert s["properties"]["q2"]["properties"]["answer"]["type"] == ["boolean", "null"]
    assert s["properties"]["q4"]["properties"]["answer"]["enum"] == ["open", "closed", None]
    assert s["properties"]["q1"]["required"] == ["answer", "quote"]
    with pytest.raises(ValueError):
        Question(question="State?", type="choice", choices=["open", " open "])


def _run_until_idle(monkeypatch, results: dict):
    """Run the runner until no job is running; `results` maps a document to its Analysis or an exception."""
    async def fake(llm, os_client, kb, doc, questions):
        r = results[doc]
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(analysis, "analyze", fake)
    monkeypatch.setattr(analysis, "direct", fake)

    async def main():
        task = asyncio.create_task(batch.loop(None, None))
        for _ in range(200):
            await asyncio.sleep(0.02)
            if not any(j["status"] == "running" for j in await asyncio.to_thread(batch.list_for, "u1")):
                break
        task.cancel()

    asyncio.run(main())


def test_a_job_runs_records_each_document_and_continues_the_failed(app_db, monkeypatch):
    ok = Analysis("ok", [{"answer": "KM 200", "quote": "KM 200", "quote_found": True},
                         {"answer": False, "quote": "Nicht abgeschlossen", "quote_found": True},
                         {"answer": None, "quote": "", "quote_found": False},
                         {"answer": "open", "quote": "offen", "quote_found": False}], tokens=900, parts=1, ms=5)
    job = batch.create("u1", "a", "8D", QUESTIONS, ["a.pdf", "b.pdf", "c.pdf", "a.pdf"])
    assert [i["doc"] for i in job["items"]] == ["a.pdf", "b.pdf", "c.pdf"]  # duplicates dropped
    _run_until_idle(monkeypatch, {"a.pdf": ok, "b.pdf": Analysis("too_long", tokens=200_000), "c.pdf": RuntimeError("boom")})

    job = batch.get("u1", job["id"])
    assert job["status"] == "done" and job["counts"] == {"ok": 1, "too_long": 1, "error": 1}
    assert job["items"][2]["error"] == "RuntimeError: boom"
    rows = list(csv.reader(io.StringIO(batch.export_csv(job))))
    assert rows[0][:4] == ["document", "status", "Which machine?", "Which machine? (quote)"]
    assert rows[1][2:6] == ["KM 200", "KM 200", "no", "Nicht abgeschlossen"] and rows[1][6] == ""

    # Continuing reads only the failed document; the others keep their results.
    assert batch.resume("u1", job["id"])
    _run_until_idle(monkeypatch, {"c.pdf": ok})
    job = batch.get("u1", job["id"])
    assert job["counts"] == {"ok": 2, "too_long": 1}

    assert batch.get("u2", job["id"]) is None and not batch.delete("u2", job["id"])
    assert batch.delete("u1", job["id"]) and batch.list_for("u1") == []


def test_the_csv_export_keeps_document_text_from_running_as_formulas():
    job = {"questions": [{"question": "=1+1"}],
           "items": [{"doc": "@SUM(A1).pdf", "status": "ok", "answers": [{"answer": "-0,05", "quote": "+41 =HYPERLINK(x)"}]},
                     {"doc": "b.pdf", "status": "ok", "answers": [{"answer": 12.5, "quote": "-Toleranz"}]}]}
    rows = list(csv.reader(io.StringIO(batch.export_csv(job))))
    assert rows[0][2:] == ["'=1+1", "'=1+1 (quote)"]
    assert rows[1] == ["'@SUM(A1).pdf", "ok", "-0,05", "'+41 =HYPERLINK(x)"]  # a plain number stays one
    assert rows[2][2:] == ["12.5", "'-Toleranz"]


def test_a_job_stopped_while_a_document_is_read_has_none_under_way_after(app_db, monkeypatch):
    job = batch.create("u1", "a", "", QUESTIONS[:1], ["a.pdf", "b.pdf"])
    seen = {}

    async def reading(llm, os_client, kb, doc, questions):
        seen["current"] = (await asyncio.to_thread(batch.get, "u1", job["id"]))
        seen["current"] = (seen["current"]["current"], seen["current"]["current_ms"])
        await asyncio.to_thread(batch.stop, "u1", job["id"])
        return Analysis("ok", [{"answer": "x", "quote": "", "quote_found": False}], tokens=1, parts=1, ms=1)

    monkeypatch.setattr(analysis, "analyze", reading)

    async def main():
        task = asyncio.create_task(batch.loop(None, None))
        for _ in range(100):
            await asyncio.sleep(0.02)
            if (await asyncio.to_thread(batch.get, "u1", job["id"]))["counts"].get("ok"):
                break
        task.cancel()

    asyncio.run(main())
    after = batch.get("u1", job["id"])
    assert seen["current"][0] == "a.pdf" and 0 <= seen["current"][1] < 5000
    assert (after["status"], after["current"], after["current_ms"], after["counts"]) == ("stopped", None, None, {"ok": 1, "pending": 1})


def test_a_stopped_job_is_not_run(app_db, monkeypatch):
    job = batch.create("u1", "a", "", QUESTIONS[:1], ["a.pdf"])
    assert batch.stop("u1", job["id"])
    _run_until_idle(monkeypatch, {})
    job = batch.get("u1", job["id"])
    assert job["status"] == "stopped" and job["counts"] == {"pending": 1}


def test_batch_routes_follow_kb_access_and_ownership(app_db):
    client = TestClient(api.app)
    auth.create_local_user("admin", PASSWORD, "Admin", [], is_admin=True)
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": PASSWORD})
    client.cookies.clear()
    admin = {"Authorization": f"Bearer {r.json()['token']}"}
    for kb in ("a", "b"):
        client.put(f"/api/v1/admin/kbs/{kb}", json={"title": kb.upper()}, headers=admin)
    body = {"kb": "a", "questions": [{"question": "Which machine?"}], "docs": ["a.pdf"]}

    _, secret = tokens.create("script", False, ["a"], ["batch"], None)
    script = {"Authorization": f"Bearer {secret}"}
    created = client.post("/api/v1/batch/jobs", json=body, headers=script)
    assert created.status_code == 201 and created.json()["owner"].startswith("token:")
    assert client.post("/api/v1/batch/jobs", json=body | {"kb": "b"}, headers=script).status_code == 404
    assert [j["id"] for j in client.get("/api/v1/batch/jobs", headers=script).json()] == [created.json()["id"]]
    # Another caller does not see it.
    assert client.get(f"/api/v1/batch/jobs/{created.json()['id']}", headers=admin).status_code == 404
    _, no_scope = tokens.create("reader", False, ["a"], ["search"], None)
    assert client.get("/api/v1/batch/jobs", headers={"Authorization": f"Bearer {no_scope}"}).status_code == 403
    assert client.post("/api/v1/batch/jobs", json=body | {"questions": [{"question": "x", "type": "choice", "choices": ["y"]}]},
                       headers=script).status_code == 422

    assert client.put("/api/v1/batch/question-sets/8D checks", json={"questions": body["questions"]}, headers=script).status_code == 200
    assert client.get("/api/v1/batch/question-sets", headers=script).json()[0]["name"] == "8D checks"
    assert client.delete("/api/v1/batch/question-sets/8D checks", headers=script).status_code == 204

    # Questions or an instruction (direct mode), never both or neither.
    direct = {"kb": "a", "instruction": "  Rewrite it.  ", "docs": ["a.pdf"]}
    for wrong in ({**direct, "questions": body["questions"]}, {**direct, "instruction": " "}):
        assert client.post("/api/v1/batch/jobs", json=wrong, headers=script).status_code == 422
    job = client.post("/api/v1/batch/jobs", json=direct, headers=script).json()
    assert (job["instruction"], job["questions"]) == ("Rewrite it.", [])
    assert client.get(f"/api/v1/batch/jobs/{job['id']}/export?format=zip", headers=script).status_code == 200
    assert client.get(f"/api/v1/batch/jobs/{created.json()['id']}/export?format=zip", headers=script).status_code == 422
    assert client.put("/api/v1/batch/question-sets/Rewrite", json={"instruction": "Rewrite it."}, headers=script).status_code == 200
    assert client.get("/api/v1/batch/question-sets", headers=script).json() == [
        {"name": "Rewrite", "questions": [], "instruction": "Rewrite it.", "updated_at": ANY}]


def test_a_batch_job_is_hidden_once_its_kb_is_no_longer_readable(app_db):
    client = TestClient(api.app)
    auth.create_local_user("admin", PASSWORD, "Admin", [], is_admin=True)
    auth.create_local_user("anna", PASSWORD, "Anna", ["qm"], is_admin=False)
    heads = {}
    for name in ("admin", "anna"):
        r = client.post("/api/v1/auth/login", json={"username": name, "password": PASSWORD})
        client.cookies.clear()
        heads[name] = {"Authorization": f"Bearer {r.json()['token']}"}
    client.put("/api/v1/admin/kbs/a", json={"title": "A"}, headers=heads["admin"])
    client.put("/api/v1/admin/kbs/a/groups", json={"groups": ["qm"]}, headers=heads["admin"])
    body = {"kb": "a", "questions": [{"question": "Which machine?"}], "docs": ["a.pdf"]}
    job_id = client.post("/api/v1/batch/jobs", json=body, headers=heads["anna"]).json()["id"]
    assert client.get(f"/api/v1/batch/jobs/{job_id}/export", headers=heads["anna"]).status_code == 200

    client.put("/api/v1/admin/kbs/a/groups", json={"groups": ["hr"]}, headers=heads["admin"])
    assert client.get("/api/v1/batch/jobs", headers=heads["anna"]).json() == []
    for path in ("", "/export", "/export?format=json"):
        assert client.get(f"/api/v1/batch/jobs/{job_id}{path}", headers=heads["anna"]).status_code == 404
    assert client.post(f"/api/v1/batch/jobs/{job_id}/resume", headers=heads["anna"]).status_code == 404
    # Deleting one's own job stays possible.
    assert client.delete(f"/api/v1/batch/jobs/{job_id}", headers=heads["anna"]).status_code == 204


def test_a_long_document_is_read_in_parts_and_the_answers_combined(monkeypatch):
    """A document over the context: each part asked alone, then one call
    combines the part answers; the quote is checked against the whole text."""
    from haystack.dataclasses import ChatMessage

    chunks = [f"Abschnitt {i}: " + "Text " * 50 for i in range(6)] + ["Maschine: KM 200, Seriennummer 42."]
    calls = []

    async def document_text(os_client, index, kb, doc):
        return chunks, "Prüfbericht KM 200 (pruefbericht)"

    async def count(messages):
        # About one token per word; the model takes 400 tokens, so the document needs parts.
        return sum(len(m["content"].split()) for m in messages), 400 + analysis._REPLY_BASE + analysis._REPLY_PER_QUESTION + analysis.REASONING_TOKENS

    class Llm:
        async def run_async(self, messages, generation_kwargs):
            user = messages[-1].text
            calls.append(user)
            found = "KM 200" in user and "Answers by part" not in user
            reply = {"q1": {"answer": "KM 200", "quote": "Maschine: KM 200, Seriennummer 42."} if found or "Answers by part" in user
                     else {"answer": None, "quote": ""}}
            return {"replies": [ChatMessage.from_assistant(json.dumps(reply), meta={"finish_reason": "stop", "usage": {"prompt_tokens": 10}})]}

    monkeypatch.setattr(analysis, "document_text", document_text)
    monkeypatch.setattr(analysis, "count_tokens", count)
    monkeypatch.setattr(analysis.debug, "enabled", lambda: False)
    a = asyncio.run(analysis.analyze(Llm(), None, "a", "d.pdf", [Question(question="Welche Maschine?")]))
    assert a.status == "ok" and a.parts > 1 and len(calls) == a.parts + 1
    assert all("This is part" in c for c in calls[:-1]) and "Answers by part" in calls[-1]
    # The document is named by its title (the DMS title, else the file name), not its storage path.
    assert '<document name="Prüfbericht KM 200 (pruefbericht)">' in calls[0]
    assert a.answers == [{"answer": "KM 200", "quote": "Maschine: KM 200, Seriennummer 42.", "quote_found": True}]
    assert a.usage == {"prompt_tokens": 10 * len(calls)}

    monkeypatch.setattr(analysis.settings(), "analysis_max_parts", 1)
    assert asyncio.run(analysis.analyze(Llm(), None, "a", "d.pdf", [Question(question="Welche Maschine?")])).status == "too_long"


def test_a_direct_job_keeps_each_reply_and_zips_them_as_markdown(app_db, monkeypatch):
    job = batch.create("u1", "a", "", [], ["x/Vorschrift A.docx", "y/Vorschrift A.pdf", "Lang.pdf"], "Rewrite it.")

    def reply(md: str) -> Analysis:
        return Analysis("ok", [{"answer": md}], tokens=900, parts=1, ms=5)

    _run_until_idle(monkeypatch, {"x/Vorschrift A.docx": reply("# A\n\nNeu."), "y/Vorschrift A.pdf": reply("# A2"),
                                  "Lang.pdf": Analysis("too_long", tokens=200_000)})
    job = batch.get("u1", job["id"])
    assert job["counts"] == {"ok": 2, "too_long": 1} and job["items"][0]["answers"] == [{"answer": "# A\n\nNeu."}]
    with zipfile.ZipFile(io.BytesIO(batch.export_zip(job))) as z:
        assert sorted(z.namelist()) == ["Vorschrift A-2.md", "Vorschrift A.md"]
        assert z.read("Vorschrift A.md").decode() == "# A\n\nNeu.\n"


def test_direct_mode_reads_the_whole_document_and_keeps_the_markdown(monkeypatch):
    from haystack.dataclasses import ChatMessage

    calls = []

    async def document_text(os_client, index, kb, doc):
        return ["Vorschrift 12\nDie Anforderungen werden in der Word-Vorlage erfasst."], "Vorschrift 12 (v12)"

    context = {"tokens": 30_000}

    async def count(messages):
        return sum(len(m["content"].split()) for m in messages), context["tokens"]

    class Llm:
        finish = "stop"

        async def run_async(self, messages, streaming_callback, generation_kwargs):
            calls.append((messages[-1].text, generation_kwargs["max_tokens"]))
            return {"replies": [ChatMessage.from_assistant("```markdown\n# Vorschrift 12\n\nIn Form Boost erfasst.\n```",
                                                           meta={"finish_reason": self.finish, "usage": {"prompt_tokens": 10}})]}

    monkeypatch.setattr(analysis, "document_text", document_text)
    monkeypatch.setattr(analysis, "count_tokens", count)
    monkeypatch.setattr(analysis.debug, "enabled", lambda: False)
    instruction = "Use Form Boost instead of the Word template."
    a = asyncio.run(analysis.direct(Llm(), None, "a", "v12.docx", instruction))
    assert a.status == "ok" and a.answers == [{"answer": "# Vorschrift 12\n\nIn Form Boost erfasst."}]
    user, max_tokens = calls[0]
    assert "Word-Vorlage" in user and user.endswith("Instruction:\nUse Form Boost instead of the Word template.")
    assert max_tokens == 30_000 - a.tokens  # all the room the context leaves

    # Not read in parts: too little room for a reply as long as the document.
    context["tokens"] = a.tokens * 2 + analysis.REASONING_TOKENS - 1
    assert asyncio.run(analysis.direct(Llm(), None, "a", "v12.docx", instruction)).status == "too_long" and len(calls) == 1
    context["tokens"] = 30_000
    llm = Llm()
    llm.finish = "length"
    with pytest.raises(RuntimeError, match="'length'"):
        asyncio.run(analysis.direct(llm, None, "a", "v12.docx", instruction))
