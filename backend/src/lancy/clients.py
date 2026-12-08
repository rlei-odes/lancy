"""The clients the API shares, set up by its lifespan (lancy.api) and closed
when it ends: OpenSearch, the query embedder, the reranker, the LLM, and an
HTTP client for plain calls to vLLM (the batch analysis's token counts).
Module attributes rather than the app's state, so the route modules and
lancy.answering reach them without importing the app; tests replace them."""

from typing import Any

import httpx
from haystack.components.generators.chat import OpenAIChatGenerator
from opensearchpy import AsyncOpenSearch

os_client: AsyncOpenSearch = None  # type: ignore[assignment]
embedder: Any = None
ranker: Any = None
llm: OpenAIChatGenerator = None  # type: ignore[assignment]
http: httpx.AsyncClient = None  # type: ignore[assignment]
