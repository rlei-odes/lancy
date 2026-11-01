"""Cross-encoder reranking on vLLM's `/v1/rerank`."""

from dataclasses import replace
from typing import Any

import httpx
from haystack import Document, component
from haystack.utils import Secret
from haystack_integrations.components.rankers.jina import JinaRanker

from lancy.config import settings


@component
class VllmRanker(JinaRanker):
    """JinaRanker with a request timeout and HTTP errors raised.

    vLLM serves the Jina rerank format, so request and response handling are
    JinaRanker's. Its async client uses httpx's 5 s default timeout, which 50
    long candidates can exceed, and it does not check the status, so a vLLM
    error (an input over the model's length limit) would surface as a missing
    key instead of vLLM's message.
    """

    def __init__(self, *, model: str, base_url: str, timeout_s: float, doc_title: bool) -> None:
        # vLLM serves without a key; the ranker still sends one.
        # Not super(): @component builds a new class, which breaks zero-argument super().
        JinaRanker.__init__(self, model=model, api_key=Secret.from_token("unused"), base_url=base_url)
        self.timeout_s = timeout_s
        self.doc_title = doc_title

    @component.output_types(documents=list[Document], meta=dict[str, Any])
    async def run_async(
        self,
        query: str,
        documents: list[Document],
        top_k: int | None = None,
        score_threshold: float | None = None,
    ) -> dict[str, Any]:
        if not documents:
            return {"documents": []}
        # The reranker reads the document title before the chunk, as the embedder
        # does; the documents returned keep their own content.
        scored = (
            [replace(d, content=f"{d.meta['doc_title']}\n{d.content}") for d in documents] if self.doc_title else documents
        )
        data, top_k, score_threshold = self._prepare_request_data(query, scored, top_k, score_threshold)
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            response = await client.post(self.base_url, json=data, headers=self._headers)
        response.raise_for_status()
        return self._parse_response(response.json(), documents, top_k, score_threshold)


def ranker() -> VllmRanker:
    s = settings()
    return VllmRanker(
        model=s.rerank_model, base_url=s.rerank_url, timeout_s=s.rerank_timeout_s, doc_title=s.rerank_doc_title
    )
