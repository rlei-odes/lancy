"""The agent loop's own rules (lancy.agent), offline: a scripted LLM in place
of Gemma, a dictionary in place of retrieval."""

import asyncio

from haystack import Document, component
from haystack.dataclasses import ChatMessage, ToolCall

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


def test_a_repeated_query_is_refused_and_counted():
    llm = ScriptedLlm(["Spannfrequenz WI-SRV-011 Rev. B", "Spannfrequenz WI-SRV-011 Rev. B"])
    gathered = asyncio.run(agent.gather(llm, "Warum riss der Zahnriemen?", retrieve))
    assert [(st.by, st.passages) for st in gathered.steps][1:] == [("agent", ["S3", "S1"]), ("agent", [])]
    assert "already" in llm.tool_results[1]


def test_pool_ordered_by_the_best_part_with_handles_renumbered():
    llm = ScriptedLlm(["Spannfrequenz WI-SRV-011 Rev. B"])
    gathered = asyncio.run(agent.gather(llm, "Warum riss der Zahnriemen?", retrieve))
    gathered.parts = [{"part": "Warum riss er?", "source": "S1"}, {"part": "Welche Frequenz gilt?", "source": "S3"}]
    scores = {"Warum riss der Zahnriemen?": {"a": 0.9, "b": 0.2, "c": 0.1},
              "Warum riss er?": {"a": 0.8, "b": 0.3, "c": 0.1},
              "Welche Frequenz gilt?": {"a": 0.1, "b": 0.1, "c": 0.95}}

    async def rerank(query, docs):
        return sorted((Document(id=d.id, content=d.content, meta=d.meta, score=scores[query][d.id]) for d in docs),
                      key=lambda d: -d.score)

    asyncio.run(agent.order_by_parts(gathered, "Warum riss der Zahnriemen?", rerank))
    assert [d.id for d in gathered.documents] == ["c", "a", "b"]  # c answers one part best of all
    assert [d.score for d in gathered.documents] == [0.95, 0.9, 0.3]
    assert gathered.steps[0].passages == ["S2", "S3"] and gathered.steps[1].passages == ["S1", "S2"]
    assert [p["source"] for p in gathered.parts] == ["S2", "S1"]
