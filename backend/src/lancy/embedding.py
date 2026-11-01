"""Embedders on vLLM's OpenAI-compatible `/v1/embeddings`."""

from haystack.components.embedders import OpenAIDocumentEmbedder, OpenAITextEmbedder
from haystack.utils import Secret

from lancy.config import settings

# vLLM serves without a key; the OpenAI client still requires one.
_NO_KEY = Secret.from_token("unused")


def document_embedder() -> OpenAIDocumentEmbedder:
    s = settings()
    return OpenAIDocumentEmbedder(
        api_key=_NO_KEY,
        api_base_url=s.embed_base_url,
        model=s.embed_model,
        batch_size=32,
        progress_bar=False,
        meta_fields_to_embed=["doc_title"] if s.embed_doc_title else None,
    )


def query_embedder() -> OpenAITextEmbedder:
    s = settings()
    return OpenAITextEmbedder(
        api_key=_NO_KEY, api_base_url=s.embed_base_url, model=s.embed_model, prefix=s.embed_query_prefix
    )
