"""Usage statistics for admins, computed on demand from the app database:
answers (from their records), logins and ingestion (from the event log), and
the size of what the database holds. Counts and times only, never question
or document text."""

import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from statistics import median, quantiles

from lancy import db


def _spread(values: list[float]) -> dict | None:
    """Median and 95th percentile, rounded."""
    if not values:
        return None
    p95 = quantiles(values, n=20)[-1] if len(values) > 1 else values[0]
    return {"median": round(median(values), 1), "p95": round(p95, 1)}


def usage(days: int) -> dict:
    """The last `days` days, by UTC day. Blocking."""
    since = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="milliseconds")

    def tx(con):
        answers = con.execute(
            "SELECT created_at, kb, user_id, status, conversation_id, steps, agent, usage, timings_ms"
            " FROM answer_record WHERE created_at > ?", (since,)).fetchall()
        events = con.execute("SELECT kind, outcome, username FROM event_log WHERE created_at > ?", (since,)).fetchall()
        totals = {table: con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                  for table in ("app_user", "conversation", "answer_record", "event_log", "api_token", "kb")}
        return answers, events, totals

    answers, events, totals = db.run(tx)
    per_day: Counter[str] = Counter()
    per_kb: Counter[str] = Counter()
    status: Counter[str] = Counter()
    users, agent, follow_ups, in_conversations = set(), 0, 0, 0
    prompt_tokens = completion_tokens = 0
    generate, total, speed = [], [], []
    for created_at, kb, user_id, st, conversation_id, steps, agent_run, usage_json, timings_json in answers:
        per_day[created_at[:10]] += 1
        per_kb[kb] += 1
        status[st] += 1
        if user_id:
            users.add(user_id)
        agent += agent_run is not None
        in_conversations += conversation_id is not None
        first = (json.loads(steps) or [{}])[0] if steps else {}
        follow_ups += first.get("by") == "conversation"
        u, t = json.loads(usage_json), json.loads(timings_json)
        prompt_tokens += u.get("prompt_tokens", 0)
        completion_tokens += u.get("completion_tokens", 0)
        if "generate" in t:
            generate.append(t["generate"])
            if u.get("answer_completion_tokens") and t["generate"] > 0:
                speed.append(u["answer_completion_tokens"] / (t["generate"] / 1000))
        if "total" in t:
            total.append(t["total"])
    logins = Counter(o for k, o, _ in events if k == "login")
    ingest = Counter(o for k, o, _ in events if k == "ingest")
    first_day = (datetime.now(UTC) - timedelta(days=days - 1)).date()
    return {
        "days": days,
        "answers": {
            "total": len(answers),
            "users": len(users),
            # Every day of the period, those without answers as 0.
            "per_day": [[str(first_day + timedelta(days=i)), per_day.get(str(first_day + timedelta(days=i)), 0)]
                        for i in range(days)],
            "per_kb": dict(per_kb.most_common()),
            "status": dict(status),
            "agent": agent,
            "in_conversations": in_conversations,
            "follow_ups": follow_ups,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "generate_ms": _spread(generate),
            "total_ms": _spread(total),
            "tokens_per_s": _spread(speed),
        },
        "logins": {**dict(logins), "users": len({u for k, o, u in events if k == "login" and o == "success"})},
        "ingest": dict(ingest),
        "database": {"users": totals["app_user"], "conversations": totals["conversation"],
                     "answer_records": totals["answer_record"], "events": totals["event_log"],
                     "api_tokens": totals["api_token"], "kbs": totals["kb"]},
    }
