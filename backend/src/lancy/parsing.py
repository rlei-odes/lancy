"""Docling conversion and structure-aware chunking into Haystack documents.

Docling's email backend converts a message's headers and body but never parses
its attachments, so attachments are split off here and converted as child
documents of the message (see docs/build-vs-use.md).
"""

import hashlib
import logging
import tempfile
from dataclasses import dataclass, field
from email import message_from_bytes, policy
from email.message import EmailMessage
from functools import lru_cache
from pathlib import Path

from docling.chunking import HybridChunker
from docling.datamodel.backend_options import EmailBackendOptions
from docling.datamodel.base_models import InputFormat
from docling.document_converter import DocumentConverter, EmailFormatOption
from docling_core.transforms.chunker.hierarchical_chunker import ChunkingDocSerializer, ChunkingSerializerProvider
from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer
from docling_core.transforms.serializer.markdown import MarkdownParams, MarkdownTableSerializer
from docling_core.types.doc import DoclingDocument
from haystack import Document
from transformers import AutoTokenizer

from lancy.config import settings

logger = logging.getLogger(__name__)

# Attachments without a text path until image captioning (P1); kept by name in
# the message's attachment list.
_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".gif", ".tif", ".tiff", ".bmp"}


@dataclass
class Part:
    """One converted unit: a file, or an email attachment inside one."""

    doc: DoclingDocument
    attachment: str | None = None
    envelope: str = ""  # provenance line prepended to every attachment chunk


@dataclass
class ParseResult:
    parts: list[Part]
    skipped: list[str] = field(default_factory=list)  # attachments indexed by name only


@lru_cache
def _converter() -> DocumentConverter:
    return DocumentConverter(
        format_options={
            InputFormat.EMAIL: EmailFormatOption(backend_options=EmailBackendOptions(list_attachments=True)),
        }
    )


class _MarkdownTables(ChunkingSerializerProvider):
    """Tables as compact Markdown rows instead of HybridChunker's default
    "row, column = value" triplets, which pull a row's cells apart."""

    def get_serializer(self, doc: DoclingDocument) -> ChunkingDocSerializer:
        return ChunkingDocSerializer(
            doc=doc, table_serializer=MarkdownTableSerializer(), params=MarkdownParams(compact_tables=True)
        )


@lru_cache
def _chunker() -> HybridChunker:
    s = settings()
    tokenizer = HuggingFaceTokenizer(
        tokenizer=AutoTokenizer.from_pretrained(s.tokenizer), max_tokens=s.chunk_max_tokens
    )
    return HybridChunker(tokenizer=tokenizer, serializer_provider=_MarkdownTables())


def _convert(path: Path) -> DoclingDocument:
    result = _converter().convert(path)
    if result.errors:
        raise RuntimeError(f"{path.name}: Docling reported {len(result.errors)} errors: {result.errors[0]}")
    return result.document


def _envelope(msg: EmailMessage, attachment: str) -> str:
    """One line naming the attachment and its message: a retrieved attachment
    chunk is often seen without the message chunk."""
    parts = [f'Attachment "{attachment}"']
    for name in ("From", "To", "Date", "Subject"):
        if value := msg.get(name):
            parts.append(f"{name}: {' '.join(str(value).split())}")
    return f"[{' · '.join(parts)}]"


def parse(path: Path) -> ParseResult:
    """Convert a file into one or more Docling documents. Blocking."""
    if path.suffix.lower() != ".eml":
        return ParseResult([Part(_convert(path))])

    msg = message_from_bytes(path.read_bytes(), policy=policy.default)
    result = ParseResult([Part(_convert(path))])
    with tempfile.TemporaryDirectory() as tmp:
        for attachment in msg.iter_attachments():
            name = attachment.get_filename()
            if not name:
                raise ValueError(f"{path.name}: attachment without a filename")
            if Path(name).suffix.lower() in _IMAGE_SUFFIXES:
                result.skipped.append(name)
                continue
            payload = attachment.get_content()
            target = Path(tmp) / Path(name).name
            target.write_bytes(payload if isinstance(payload, bytes) else payload.encode())
            result.parts.append(Part(_convert(target), attachment=name, envelope=_envelope(msg, name)))
    return result


def _pages(chunk) -> tuple[int | None, int | None]:
    pages = [p.page_no for item in chunk.meta.doc_items for p in item.prov]
    return (min(pages), max(pages)) if pages else (None, None)


def chunk(result: ParseResult, kb: str, doc: str) -> list[Document]:
    """Chunk every part; `doc` is the corpus-relative path of the source file. Blocking."""
    chunker = _chunker()
    documents = []
    for part in result.parts:
        for i, c in enumerate(chunker.chunk(part.doc)):
            # Heading path prepended, so BM25 and the embedding both see where
            # the chunk sits.
            text = chunker.contextualize(c)
            if part.envelope:
                text = f"{part.envelope}\n{text}"
            page_start, page_end = _pages(c)
            key = f"{kb}\x00{doc}\x00{part.attachment or ''}\x00{i}\x00{text}"
            documents.append(
                Document(
                    id=hashlib.sha256(key.encode()).hexdigest(),
                    content=text,
                    meta={
                        "kb": kb,
                        "doc": doc,
                        "attachment": part.attachment,
                        "chunk_index": i,
                        "headings": c.meta.headings or [],
                        "page_start": page_start,
                        "page_end": page_end,
                    },
                )
            )
    return documents
