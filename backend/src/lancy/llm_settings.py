"""The LLM an admin sets at runtime: the endpoint, the model and the thinking
settings, saved over the deployment's (`LLM_BASE_URL`, `LLM_MODEL`,
`LLM_REASONING_EFFORT`, `LLM_THINKING_LEVELS`), from the next question on.
The key stays in the environment (`LLM_API_KEY`), as the directory's secrets
do: the app database holds no credentials.

Only the API process talks to the LLM (answers, the agent, batch analysis),
so the settings in force are kept in memory: read at start, replaced on
save. `check` tries an endpoint before it is saved: that it answers, serves
the model, makes a tool call and writes JSON to a schema, which is what
answers and the agent need of it.
"""

import json
from datetime import UTC, datetime

import httpx
from pydantic import BaseModel, Field, model_validator

from lancy import db
from lancy.config import settings
from lancy.directory import Steps

_KEY = "llm"
_CHECK_TIMEOUT_S = 180  # one step; a thinking model takes a while even for a short reply


class LLM(BaseModel):
    # The OpenAI-compatible endpoint, with /v1.
    base_url: str = Field(min_length=1, pattern=r"^https?://\S+$")
    # The served model name (`id` in the endpoint's /v1/models).
    model: str = Field(min_length=1)
    # The thinking level answers use unless one is chosen; empty: the model's own.
    reasoning_effort: str = ""
    # The levels a person may choose, comma-separated, as the model's chat
    # template names them; empty for a model without thinking levels.
    thinking_levels: str = ""

    @model_validator(mode="after")
    def _effort_among_levels(self):
        if self.reasoning_effort and self.levels() and self.reasoning_effort not in self.levels():
            raise ValueError(f"reasoning_effort must be one of the thinking levels ({', '.join(self.levels())})")
        return self

    def levels(self) -> list[str]:
        return [x.strip() for x in self.thinking_levels.split(",") if x.strip()]


# The settings in force, with the environment's settings object they were read
# under: a new one (settings.cache_clear) reads them again.
_current: tuple[object, LLM] | None = None


def defaults() -> LLM:
    s = settings()
    return LLM(base_url=s.llm_base_url, model=s.llm_model, reasoning_effort=s.llm_reasoning_effort or "",
               thinking_levels=s.llm_thinking_levels)


def saved() -> dict:
    """What an admin saved. Blocking."""
    row = db.run(lambda con: con.execute("SELECT value FROM app_setting WHERE key = ?", (_KEY,)).fetchone())
    return json.loads(row[0]) if row else {}


def load() -> LLM:
    """Read the settings in force: the saved ones over the deployment's. Blocking."""
    global _current
    llm = LLM(**(defaults().model_dump() | saved()))
    _current = (settings(), llm)
    return llm


def current() -> LLM:
    """The settings in force, from memory: the saved ones once the API has
    read them (`load`, at its start and on each save), the deployment's
    before. Never reads the app database itself, so code outside the API
    process (the worker, tests without the database) gets the deployment's."""
    if _current is not None and _current[0] is settings():
        return _current[1]
    return defaults()


def save(llm: LLM | None) -> LLM:
    """Save the settings; None returns to the deployment's. Blocking."""
    def tx(con):
        if llm is None:
            con.execute("DELETE FROM app_setting WHERE key = ?", (_KEY,))
        else:
            con.execute(
                "INSERT INTO app_setting VALUES (?, ?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value,"
                " updated_at = excluded.updated_at",
                (_KEY, llm.model_dump_json(), datetime.now(UTC).isoformat(timespec="milliseconds")))
    db.run(tx)
    return load()


def _headers() -> dict:
    key = settings().llm_api_key
    return {"Authorization": f"Bearer {key.get_secret_value()}"} if key else {}


def _chat_body(llm: LLM, messages: list[dict], **extra) -> dict:
    body = {"model": llm.model, "messages": messages, "temperature": 0, "max_tokens": 4096} | extra
    if llm.reasoning_effort and llm.levels():
        body["chat_template_kwargs"] = {"reasoning_effort": llm.reasoning_effort}
    return body


def _failure(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        if exc.response.status_code == 401:
            return "HTTP 401: the endpoint wants another key (LLM_API_KEY)"
        return f"HTTP {exc.response.status_code}: {exc.response.text[:200]}"
    return f"{type(exc).__name__}: {exc}"[:300]


def _client() -> httpx.AsyncClient:
    """The check's HTTP client; tests replace it."""
    return httpx.AsyncClient(timeout=_CHECK_TIMEOUT_S, headers=_headers())


_TOOL = {"type": "function", "function": {
    "name": "search", "description": "Search the documents.",
    "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}}
_SCHEMA = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"],
           "additionalProperties": False}


async def check(llm: LLM) -> list[dict]:
    """The endpoint tried step by step, unsaved: it answers, serves the model
    (with its context length), makes a tool call when one is required, and
    writes JSON to a schema. Stops at the first failure. Sends no document
    text."""
    t = Steps(["endpoint", "model", "tool call", "JSON output"])
    base = llm.base_url.rstrip("/")
    async with _client() as http:
        try:
            r = (await http.get(f"{base}/models")).raise_for_status().json()
        except (httpx.HTTPError, ValueError) as exc:
            return t.fail(_failure(exc))
        served = {m["id"]: m for m in r.get("data", [])}
        t.ok(f"{base} answers: {', '.join(served) or 'no models'}")
        if llm.model not in served:
            return t.fail(f"{llm.model} is not served here")
        context = served[llm.model].get("max_model_len")
        t.ok(f"{llm.model}, context {context:,} tokens" if context else llm.model)
        try:
            r = (await http.post(f"{base}/chat/completions", json=_chat_body(
                llm, [{"role": "user", "content": "Find the tightening torque of the M8 screws."}],
                tools=[_TOOL], tool_choice="required"))).raise_for_status().json()
            calls = r["choices"][0]["message"].get("tool_calls") or []
            args = json.loads(calls[0]["function"]["arguments"]) if calls else None
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
            return t.fail(_failure(exc))
        if not calls or not isinstance(args, dict):
            return t.fail("no tool call in the reply: the endpoint needs tool calls on"
                          " (vLLM: --enable-auto-tool-choice and the model's --tool-call-parser)")
        t.ok(f"{calls[0]['function']['name']}({json.dumps(args, ensure_ascii=False)})")
        try:
            r = (await http.post(f"{base}/chat/completions", json=_chat_body(
                llm, [{"role": "user", "content": "What is the capital of Switzerland? Answer briefly."}],
                response_format={"type": "json_schema", "json_schema": {"name": "check", "schema": _SCHEMA}},
            ))).raise_for_status().json()
            content = r["choices"][0]["message"].get("content") or ""
            reply = json.loads(content)
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
            return t.fail(_failure(exc))
        if not isinstance(reply, dict) or not isinstance(reply.get("answer"), str):
            return t.fail(f"the reply does not match the schema: {content[:200]}")
        t.ok(f"{json.dumps(reply, ensure_ascii=False)[:200]}")
    return t.steps
