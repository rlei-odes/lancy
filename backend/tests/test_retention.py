"""Data retention (lancy.retention): what each rule removes and keeps, and
the admin routes. Offline: a fresh app database, rows written directly with
the ages under test."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from lancy import api, auth, db, events, retention

PASSWORD = "correct horse battery"


def _ago(days: int) -> str:
    return (retention.now() - timedelta(days=days)).isoformat(timespec="milliseconds")


def _conversation(cid: str, last_turn_days: int, deleted: bool = False) -> None:
    db.run(lambda con: con.execute(
        "INSERT INTO conversation (id, user_id, kb, title, created_at, updated_at, deleted_at) VALUES (?, 'u', 'a', '', ?, ?, ?)",
        (cid, _ago(last_turn_days + 30), _ago(last_turn_days), _ago(last_turn_days) if deleted else None)))


def _record(rid: str, days: int, conversation_id: str | None = None, llm_io: str | None = None) -> None:
    db.run(lambda con: con.execute(
        "INSERT INTO answer_record (id, created_at, kb, question, language, status, claims, missing, sources, model,"
        " prompt_version, timings_ms, usage, conversation_id, llm_io)"
        " VALUES (?, ?, 'a', 'q', 'en', 'answered', '[]', '', '[]', 'm', 'p', '{}', '{}', ?, ?)",
        (rid, _ago(days), conversation_id, llm_io)))


def _search(sid: str, days: int) -> None:
    db.run(lambda con: con.execute(
        "INSERT INTO search (id, user_id, kb, title, query, include_superseded, result, created_at, updated_at)"
        " VALUES (?, 'u', 'a', 'q', 'q', 0, '{}', ?, ?)", (sid, _ago(days + 30), _ago(days))))


def _event(days: int) -> None:
    db.run(lambda con: con.execute(
        "INSERT INTO event_log (created_at, kind, outcome) VALUES (?, 'login', 'success')", (_ago(days),)))


def _batch(jid: str, status: str, created_days: int, finished_days: int | None) -> None:
    def tx(con):
        con.execute("INSERT INTO batch_job (id, owner, kb, title, questions, status, created_at, finished_at)"
                    " VALUES (?, 'u', 'a', '', '[]', ?, ?, ?)",
                    (jid, status, _ago(created_days), _ago(finished_days) if finished_days is not None else None))
        con.execute("INSERT INTO batch_item (job_id, position, doc, status) VALUES (?, 0, 'd', 'ok')", (jid,))
    db.run(tx)


def _ids(table: str) -> set[str]:
    return {r[0] for r in db.run(lambda con: con.execute(f"SELECT id FROM {table}").fetchall())}


@pytest.fixture
def data(app_db):
    """Conversations last continued 400 days ago (its first turn older still),
    10 days ago (its first turn 400 days ago) and 400 days ago but deleted by its
    user; answers outside a conversation 400 and 10 days old; LLM exchanges on
    records 60 and 10 days old; events 400 and 10 days old; batch jobs
    finished 400 and 10 days ago, stopped and never finished since 400 days,
    and running since 400 days; saved searches last searched 400 and 10 days
    ago."""
    _conversation("old", 400)
    _record("old-1", 430, "old")
    _record("old-2", 400, "old")
    _conversation("recent", 10)
    _record("recent-1", 400, "recent")
    _record("recent-2", 10, "recent", llm_io="{}")
    _conversation("hidden", 400, deleted=True)
    _record("hidden-1", 400, "hidden")
    _record("api-old", 400)
    _record("api-new", 60, llm_io="{}")
    _search("search-old", 400)
    _search("search-new", 10)
    _event(400)
    _event(10)
    _batch("batch-old", "done", 401, 400)
    _batch("batch-new", "done", 401, 10)
    _batch("batch-stopped", "stopped", 400, None)
    _batch("batch-running", "running", 400, None)


def test_off_by_default_and_nothing_due(data):
    p = retention.policy()
    assert p == retention.Policy() and not p.auto
    assert retention.due(p) == {"conversations": 0, "searches": 0, "answer_records": 0, "llm_exchanges": 0,
                                "events": 0, "batch_jobs": 0}


def test_each_rule_removes_only_what_is_older(data):
    p = retention.Policy(answers_months=12, llm_io_days=30, events_months=12, batch_months=12)
    due = retention.due(p)
    assert due == {"conversations": 2, "searches": 1, "answer_records": 4, "llm_exchanges": 1, "events": 1,
                   "batch_jobs": 2}

    assert retention.apply(p, "admin-id", "admin") == due
    # A conversation goes whole by its last turn: "recent" keeps its 400-day-old first turn.
    assert _ids("conversation") == {"recent"}
    assert _ids("search") == {"search-new"}
    assert _ids("answer_record") == {"recent-1", "recent-2", "api-new"}
    io = dict(db.run(lambda con: con.execute("SELECT id, llm_io FROM answer_record").fetchall()))
    assert io["api-new"] is None and io["recent-2"] == "{}"  # the record stays, its exchange goes
    # A batch job goes with its results by its last activity; a running one stays.
    assert _ids("batch_job") == {"batch-new", "batch-running"}
    items = {r[0] for r in db.run(lambda con: con.execute("SELECT job_id FROM batch_item").fetchall())}
    assert items == {"batch-new", "batch-running"}
    assert retention.due(p) == {"conversations": 0, "searches": 0, "answer_records": 0, "llm_exchanges": 0,
                                "events": 0, "batch_jobs": 0}

    # The run itself is logged, after the delete.
    logged = events.query(kind="retention")
    assert logged["total"] == 1 and logged["events"][0]["detail"] == due
    assert retention.last_run()["by"] == "admin"


def test_a_rule_left_off_keeps_everything_it_covers(data):
    retention.apply(retention.Policy(events_months=12))
    assert len(_ids("answer_record")) == 7 and len(_ids("conversation")) == 3 and len(_ids("batch_job")) == 4


def test_automatic_run_once_a_day(data):
    retention._run_due()  # off: nothing
    assert retention.last_run() is None
    retention.set_policy(retention.Policy(auto=True, events_months=12))
    retention._run_due()
    first = retention.last_run()
    assert first["by"] is None and first["counts"]["events"] == 1
    retention._run_due()  # within a day of the last run
    assert retention.last_run() == first


def test_admin_routes(data):
    client = TestClient(api.app)
    auth.create_local_user("admin", PASSWORD, "Admin", [], is_admin=True)
    auth.create_local_user("anna", PASSWORD, "Anna", [], is_admin=False)

    def login(name):
        r = client.post("/api/v1/auth/login", json={"username": name, "password": PASSWORD})
        client.cookies.clear()
        return {"Authorization": f"Bearer {r.json()['token']}"}

    admin, anna = login("admin"), login("anna")
    assert client.get("/api/v1/admin/retention", headers=anna).status_code == 403
    assert client.post("/api/v1/admin/retention/apply", headers=anna).status_code == 403

    r = client.post("/api/v1/admin/retention/due", json={"answers_months": 12}, headers=admin)
    assert r.json()["conversations"] == 2
    assert client.put("/api/v1/admin/retention", json={"answers_months": 0}, headers=admin).status_code == 422
    assert client.put("/api/v1/admin/retention", json={"auto": True}, headers=admin).status_code == 422
    r = client.put("/api/v1/admin/retention", json={"answers_months": 12}, headers=admin)
    assert r.json()["due"]["answer_records"] == 4 and r.json()["last_run"] is None
    r = client.post("/api/v1/admin/retention/apply", headers=admin)
    assert r.json()["last_run"]["counts"]["conversations"] == 2 and r.json()["due"]["conversations"] == 0


def test_a_saved_policy_with_automatic_runs_but_no_rule_loads_without_them(app_db):
    db.run(lambda con: retention._put(con, retention._KEY, {"auto": True}))
    assert retention.policy() == retention.Policy()



def test_the_loop_survives_a_failure_it_cannot_record(monkeypatch):
    """A run that fails on the database fails its event record too; the loop goes on."""
    import asyncio

    runs = []

    def failing():
        runs.append(1)
        raise RuntimeError("database is locked")

    def unrecordable(*args, **kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(retention, "_run_due", failing)
    monkeypatch.setattr(events, "record", unrecordable)
    monkeypatch.setattr(retention, "_CHECK_SECONDS", 0.01)

    async def run():
        task = asyncio.create_task(retention.loop())
        await asyncio.sleep(0.2)
        assert not task.done()
        task.cancel()

    asyncio.run(run())
    assert len(runs) > 2
