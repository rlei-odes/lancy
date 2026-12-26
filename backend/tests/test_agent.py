"""The agent loop's own rules (lancy.agent), offline: a scripted LLM in place
of Gemma, a dictionary in place of retrieval."""

import asyncio

from haystack import Document, component
from haystack.dataclasses import ChatMessage, StreamingChunk, ToolCall

from lancy import agent

PASSAGES = {
    "Warum riss der Zahnriemen?": [Document(id="a", content="Ursache: 120 Hz", meta={"doc_title": "8D"}),
                                   Document(id="b", content="Riemen KS 350", meta={"doc_title": "Liste"})],
    "Spannfrequenz WI-SRV-011 Rev. B": [Document(id="c", content="neu 85 Hz", meta={"doc_title": "WI Rev B"}),
                                        Document(id="a", content="Ursache: 120 Hz", meta={"doc_title": "8D"})],
}


async def retrieve(query: str, top_k: int) -> list[Document]:
    return PASSAGES.get(query, [])[:top_k]


@component
class ScriptedLlm:
    """Calls search with each query in turn, then done; keeps what the tool returned."""

    def __init__(self, queries: list[str]):
        self.queries, self.tool_results = list(queries), []

    @component.output_types(replies=list[ChatMessage])
    def run(self, messages: list[ChatMessage], tools=None, **kwargs):
        raise NotImplementedError

    @component.output_types(replies=list[ChatMessage])
    async def run_async(self, messages: list[ChatMessage], tools=None, **kwargs):
        if messages[-1].tool_call_results:
            self.tool_results.append(messages[-1].tool_call_results[0].result)
        if self.queries:
            call = ToolCall(tool_name="search", arguments={"query": self.queries.pop(0)})
            return {"replies": [ChatMessage.from_assistant(tool_calls=[call])]}
        call = ToolCall(tool_name="done", arguments={"parts": [{"part": "all", "source": "S1"}]})
        return {"replies": [ChatMessage.from_assistant(tool_calls=[call])]}


def test_agent_search_joins_the_pool_with_stable_handles():
    llm = ScriptedLlm(["Spannfrequenz WI-SRV-011 Rev. B"])
    gathered = asyncio.run(agent.gather(llm, "Warum riss der Zahnriemen?", retrieve))
    assert [d.id for d in gathered.documents] == ["a", "b", "c"]  # S1, S2 from the question, S3 from the agent
    first, second = gathered.steps
    assert (first.by, first.passages, first.new) == ("question", ["S1", "S2"], 2)
    assert (second.by, second.query, second.passages, second.new) == ("agent", "Spannfrequenz WI-SRV-011 Rev. B",
                                                                      ["S3", "S1"], 1)
    # The tool shows the new passage whole and names the one seen before.
    assert '<source id="S3" document="WI Rev B">' in llm.tool_results[0]
    assert "already shown: S1" in llm.tool_results[0] and "Ursache" not in llm.tool_results[0]
    assert gathered.parts == [{"part": "all", "source": "S1"}]
    assert (gathered.exit_reason, gathered.llm_steps, gathered.tool_calls) == ("done", 2, {"search": 1, "done": 1})


def test_agent_stops_at_the_search_budget(monkeypatch):
    monkeypatch.setenv("AGENT_SEARCHES", "2")
    from lancy.config import settings

    settings.cache_clear()
    try:
        llm = ScriptedLlm(["x1", "x2", "x3", "x4", "x5"])
        gathered = asyncio.run(agent.gather(llm, "Warum riss der Zahnriemen?", retrieve))
    finally:
        settings.cache_clear()
    assert [st.by for st in gathered.steps] == ["question", "agent", "agent"]
    assert gathered.exit_reason == "max_agent_steps" and gathered.parts == []
    assert len(gathered.documents) == 2


def test_no_agent_turn_without_passages():
    llm = ScriptedLlm(["anything"])
    gathered = asyncio.run(agent.gather(llm, "nothing matches", retrieve))
    assert gathered.documents == [] and len(gathered.steps) == 1 and llm.queries == ["anything"]


def test_a_repeated_query_ends_the_loop():
    llm = ScriptedLlm(["Spannfrequenz WI-SRV-011 Rev. B", "spannfrequenz  WI-SRV-011 rev. b", "x", "y"])
    gathered = asyncio.run(agent.gather(llm, "Warum riss der Zahnriemen?", retrieve))
    # The repeat is neither searched nor recorded, and no LLM turn follows it.
    assert [(st.by, st.passages) for st in gathered.steps][1:] == [("agent", ["S3", "S1"])]
    assert gathered.exit_reason == "repeated_search" and gathered.llm_steps == 2
    assert llm.queries == ["x", "y"]


@component
class ParallelLlm:
    """Asks for four searches in one turn, then calls done."""

    def __init__(self):
        self.turns = 0

    @component.output_types(replies=list[ChatMessage])
    def run(self, messages: list[ChatMessage], tools=None, **kwargs):
        raise NotImplementedError

    @component.output_types(replies=list[ChatMessage])
    async def run_async(self, messages: list[ChatMessage], tools=None, **kwargs):
        self.turns += 1
        if self.turns == 1:
            calls = [ToolCall(tool_name="search", arguments={"query": q}) for q in ("p1", "p2", "p3", "p4")]
            return {"replies": [ChatMessage.from_assistant(tool_calls=calls)]}
        call = ToolCall(tool_name="done", arguments={"parts": [{"part": "all", "source": "S1"}]})
        return {"replies": [ChatMessage.from_assistant(tool_calls=[call])]}


def test_searches_asked_for_in_one_turn_keep_to_the_budget():
    async def slow_retrieve(query: str, top_k: int) -> list[Document]:
        await asyncio.sleep(0.05)  # the parallel calls overlap, as real searches do
        return [Document(id=query, content=query, meta={"doc_title": query})] if query != "nothing" else []

    async def first_found(query: str, top_k: int) -> list[Document]:
        return PASSAGES["Warum riss der Zahnriemen?"] if query == "Warum riss der Zahnriemen?" else await slow_retrieve(query, top_k)

    gathered = asyncio.run(agent.gather(ParallelLlm(), "Warum riss der Zahnriemen?", first_found, agent_searches=3))
    assert sum(st.by == "agent" for st in gathered.steps) == 3


def test_duplicate_parallel_searches_in_one_turn_run_once():
    @component
    class DuplicateParallelLlm:
        def __init__(self):
            self.turns = 0

        @component.output_types(replies=list[ChatMessage])
        def run(self, messages: list[ChatMessage], tools=None, **kwargs):
            raise NotImplementedError

        @component.output_types(replies=list[ChatMessage])
        async def run_async(self, messages: list[ChatMessage], tools=None, **kwargs):
            self.turns += 1
            if self.turns == 1:
                calls = [ToolCall(tool_name="search", arguments={"query": q}) for q in ("P1", "  p1  ", "p2")]
                return {"replies": [ChatMessage.from_assistant(tool_calls=calls)]}
            return {"replies": [ChatMessage.from_assistant(
                tool_calls=[ToolCall(tool_name="done", arguments={"parts": [{"part": "all", "source": "S1"}]})],
            )]}

    called = []

    async def slow_retrieve(query: str, top_k: int) -> list[Document]:
        if query == "Warum riss der Zahnriemen?":
            return PASSAGES[query]
        called.append(query)
        await asyncio.sleep(0.05)
        return [Document(id=query, content=query, meta={"doc_title": query})]

    gathered = asyncio.run(agent.gather(DuplicateParallelLlm(), "Warum riss der Zahnriemen?", slow_retrieve, agent_searches=2))
    assert len(called) == 2 and sum(st.by == "agent" for st in gathered.steps) == 2


@component
class HangingLlm:
    """One search, then a turn that never ends; streams the tokens it has."""

    def __init__(self):
        self.turns, self.cancelled, self.hanging = 0, False, asyncio.Event()

    @component.output_types(replies=list[ChatMessage])
    def run(self, messages: list[ChatMessage], tools=None, **kwargs):
        raise NotImplementedError

    @component.output_types(replies=list[ChatMessage])
    async def run_async(self, messages: list[ChatMessage], tools=None, **kwargs):
        self.turns += 1
        if callback := kwargs.get("streaming_callback"):
            await callback(StreamingChunk(content="", meta={"usage": {"completion_tokens": 40}}))
        if self.turns == 1:
            call = ToolCall(tool_name="search", arguments={"query": "Spannfrequenz WI-SRV-011 Rev. B"})
            return {"replies": [ChatMessage.from_assistant(tool_calls=[call], meta={"usage": {"completion_tokens": 40}})]}
        self.hanging.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            self.cancelled = True
            raise


def _check_cut_short(gathered: agent.Gathered, llm: HangingLlm, reason: str) -> None:
    # What it found and did until then is kept, and the turn under way is cancelled at the LLM.
    assert llm.cancelled and gathered.exit_reason == reason
    assert [d.id for d in gathered.documents] == ["a", "b", "c"] and [st.by for st in gathered.steps] == ["question", "agent"]
    assert (gathered.llm_steps, gathered.tool_calls, gathered.parts) == (1, {"search": 1, "done": 0}, [])
    assert gathered.token_usage["completion_tokens"] == 40 and gathered.messages[0].is_from("system")


def test_the_loop_ends_at_its_time_limit(monkeypatch):
    from lancy.config import settings

    monkeypatch.setenv("AGENT_TIMEOUT_S", "0.3")
    settings.cache_clear()
    try:
        llm = HangingLlm()
        _check_cut_short(asyncio.run(agent.gather(llm, "Warum riss der Zahnriemen?", retrieve)), llm, "timeout")
    finally:
        settings.cache_clear()


def test_the_loop_ends_when_told_to_answer_now_and_reports_its_turns(monkeypatch):
    monkeypatch.setattr(agent.answer, "THINKING_REPORT_S", 0)
    llm, turns = HangingLlm(), []

    async def run():
        enough = asyncio.Event()

        async def emit(event: str, data: dict) -> None:
            if event == "agent":
                turns.append(data)
                if data["turn"] == 2 and data["tokens"] == 80:
                    enough.set()

        return await agent.gather(llm, "Warum riss der Zahnriemen?", retrieve, emit=emit, agent_searches=3, enough=enough)

    _check_cut_short(asyncio.run(run()), llm, "user")
    # Turn by turn, the tokens adding up over the turns.
    assert [(t["turn"], t["tokens"], t["searches"]) for t in turns] == [(1, 0, 0), (1, 40, 0), (2, 40, 1), (2, 80, 1)]
    assert turns[0]["max_searches"] == 3


def test_stopping_the_answer_cancels_the_loop():
    llm = HangingLlm()

    async def run():
        task = asyncio.create_task(agent.gather(llm, "Warum riss der Zahnriemen?", retrieve))
        await llm.hanging.wait()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert task.cancelled() and llm.cancelled

    asyncio.run(run())
