"""Retrieval settings an admin changes at runtime: how many hybrid candidates
the reranker scores, how many reranked passages an answer is written from,
how many searches the agent may add. Each defaults to the deployment's
setting (`RERANK_CANDIDATES`, `ANSWER_PASSAGES`, `AGENT_SEARCHES`); a value
saved here takes precedence, from the next question on. Each change moves
retrieval, so it is measured on the golden sets before it is kept
(docs/eval-plan.md); the measured values are in the admin page's hints.
"""

import json
from datetime import UTC, datetime

from pydantic import BaseModel, Field

from lancy import db
from lancy.config import settings

_KEY = "retrieval"


class Retrieval(BaseModel):
    # Hybrid candidates the reranker scores; the k-NN sub-query fetches at
    # least as many.
    rerank_candidates: int = Field(ge=5, le=300)
    # Reranked passages the answer is written from.
    answer_passages: int = Field(ge=3, le=30)
    # Searches the agent loop may add to the question's own.
    agent_searches: int = Field(ge=0, le=10)


def defaults() -> Retrieval:
    s = settings()
    return Retrieval(rerank_candidates=s.rerank_candidates, answer_passages=s.answer_passages,
                     agent_searches=s.agent_searches)


def saved() -> dict:
    """What an admin saved, field by field. Blocking."""
    row = db.run(lambda con: con.execute("SELECT value FROM app_setting WHERE key = ?", (_KEY,)).fetchone())
    return json.loads(row[0]) if row else {}


def current() -> Retrieval:
    """The settings in force: the saved ones over the deployment's. Blocking."""
    return Retrieval(**(defaults().model_dump() | saved()))


def save(r: Retrieval | None) -> None:
    """Save the settings; None returns to the deployment's. Blocking."""
    def tx(con):
        if r is None:
            con.execute("DELETE FROM app_setting WHERE key = ?", (_KEY,))
        else:
            con.execute(
                "INSERT INTO app_setting VALUES (?, ?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value,"
                " updated_at = excluded.updated_at",
                (_KEY, json.dumps(r.model_dump()), datetime.now(UTC).isoformat(timespec="milliseconds")))
    db.run(tx)
