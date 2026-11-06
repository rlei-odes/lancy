"""LLM debug: while an admin has it on, every answer record also keeps the
raw exchange with the LLM (prompts, replies, the agent's tool calls and their
results), so an answer can be traced to exactly what the model saw and said.
Off by default; the switch is an app setting, so it holds across restarts
and needs no deployment change."""

import json
from datetime import UTC, datetime

from haystack.dataclasses import ChatMessage

from lancy import db

_KEY = "llm_debug"


def enabled() -> bool:
    """Blocking."""
    row = db.run(lambda con: con.execute("SELECT value FROM app_setting WHERE key = ?", (_KEY,)).fetchone())
    return bool(row and json.loads(row[0]).get("on"))


def set_enabled(on: bool) -> None:
    """Blocking."""
    db.run(lambda con: con.execute(
        "INSERT INTO app_setting VALUES (?, ?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value,"
        " updated_at = excluded.updated_at",
        (_KEY, json.dumps({"on": on}), datetime.now(UTC).isoformat(timespec="milliseconds"))))


def messages(ms: list[ChatMessage]) -> list[dict]:
    """Chat messages as stored: role, text, tool calls, tool results."""
    out = []
    for m in ms:
        item: dict = {"role": m.role.value, "text": m.text}
        if m.tool_calls:
            item["tool_calls"] = [{"tool": c.tool_name, "arguments": c.arguments} for c in m.tool_calls]
        if m.tool_call_results:
            item["tool_results"] = [r.result for r in m.tool_call_results]
        out.append(item)
    return out
