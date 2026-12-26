"""Docling conversion and structure-aware chunking into Haystack documents.

Docling's email backend converts a message's headers and body but never parses
its attachments, so attachments are split off here and converted as child
documents of the message (see docs/build-vs-use.md).
"""

import hashlib
import json
import logging
import tempfile
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from email import message_from_bytes, policy
from email.message import EmailMessage
from functools import lru_cache
from importlib.metadata import version
from pathlib import Path

from docling.backend.docling_parse_backend import ThreadedDoclingParseDocumentBackend
from docling.backend.pypdfium2_backend import PyPdfiumDocumentBackend
from docling.chunking import HybridChunker
from docling.datamodel.backend_options import EmailBackendOptions
from docling.datamodel.base_models import ConversionStatus, InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions
from docling.document_converter import DocumentConverter, EmailFormatOption, PdfFormatOption
from docling_core.transforms.chunker.hierarchical_chunker import ChunkingDocSerializer, ChunkingSerializerProvider
from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer
from docling_core.transforms.serializer.markdown import MarkdownParams, MarkdownTableSerializer
from docling_core.types.doc import DoclingDocument
from haystack import Document
from transformers import AutoTokenizer

from lancy import language, tables
from lancy.config import settings

logger = logging.getLogger(__name__)

# The formats Lancy reads, in a push and in a corpus (docs/feature-inventory.md);
# the OpenDocument ones through odfdo. Others Docling reads stay out: HTML, SVG
# and XML, as originals are served on the app's own origin; RTF and the legacy
# Office formats, which Docling converts through LibreOffice, kept out of the
# image.
SUFFIXES = {".pdf", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".eml", ".md", ".txt"}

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
    # VLM table reader, from a fresh parse only (empty from the cache): seconds
    # per table, seconds it added to the parse, tables that kept TableFormer's
    # cells.
    table_seconds: list[float] = field(default_factory=list)
    table_added_s: float = 0
    table_fallbacks: int = 0
    table_words_fixed: int = 0  # VLM words replaced by the text layer's


def _pdf_options() -> PdfPipelineOptions:
    s = settings()
    # The timeout applies to the page pipeline (PDF); DOCX, XLSX and email
    # convert without a layout model and finish in seconds.
    if not s.table_vlm:
        return PdfPipelineOptions(document_timeout=s.parse_timeout_s)
    return PdfPipelineOptions(
        document_timeout=s.parse_timeout_s,
        table_structure_options=tables.VlmTableOptions(
            base_url=s.table_vlm_base_url, model=s.table_vlm_model, timeout_s=s.table_vlm_timeout_s
        ),
        # The table model is Lancy's plugin and calls the vLLM endpoint.
        allow_external_plugins=True,
        enable_remote_services=True,
    )


_PDF_BACKENDS = {"docling_parse": ThreadedDoclingParseDocumentBackend, "pypdfium2": PyPdfiumDocumentBackend}


@lru_cache
def _converter() -> DocumentConverter:
    return DocumentConverter(
        format_options={
            InputFormat.PDF: PdfFormatOption(
                pipeline_options=_pdf_options(), backend=_PDF_BACKENDS[settings().pdf_backend]
            ),
            InputFormat.EMAIL: EmailFormatOption(backend_options=EmailBackendOptions(list_attachments=True)),
        }
    )


class _ChunkSerializer(ChunkingSerializerProvider):
    """Tables as compact Markdown rows instead of HybridChunker's default
    "row, column = value" triplets, which pull a row's cells apart. Text stays
    unescaped: the default `escape_html` turns "> 13" into "&gt; 13" in the
    indexed text; escaping is the renderer's job."""

    def get_serializer(self, doc: DoclingDocument) -> ChunkingDocSerializer:
        return ChunkingDocSerializer(
            doc=doc,
            table_serializer=MarkdownTableSerializer(),
            params=MarkdownParams(compact_tables=True, escape_html=False),
        )


@lru_cache
def _chunker() -> HybridChunker:
    s = settings()
    tokenizer = HuggingFaceTokenizer(
        tokenizer=AutoTokenizer.from_pretrained(s.tokenizer), max_tokens=s.chunk_max_tokens
    )
    return HybridChunker(tokenizer=tokenizer, serializer_provider=_ChunkSerializer())


def _convert(path: Path, into: ParseResult) -> DoclingDocument:
    # raises_on_error=False so that a partial result (timeout) arrives here
    # with its status and errors, and is refused rather than indexed in part.
    tables.pages_read = None
    try:
        result = _converter().convert(path, raises_on_error=False)
    finally:
        tables.pages_read = None
    if result.status != ConversionStatus.SUCCESS or result.errors:
        detail = result.errors[0].error_message if result.errors else "no error recorded"
        raise RuntimeError(f"{path.name}: Docling conversion {result.status.value}: {detail}")
    if timing := result.timings.get(tables.TIMING_KEY):
        into.table_seconds.extend(round(s, 2) for s in timing.times)
        into.table_added_s += sum(result.timings[tables.WALL_KEY].times)
        into.table_fallbacks += result.timings[tables.FALLBACK_KEY].count
        into.table_words_fixed += result.timings[tables.FIXED_KEY].count
    return result.document


def _envelope(msg: EmailMessage, attachment: str) -> str:
    """One line naming the attachment and its message: a retrieved attachment
    chunk is often seen without the message chunk."""
    parts = [f'Attachment "{attachment}"']
    for name in ("From", "To", "Date", "Subject"):
        if value := msg.get(name):
            parts.append(f"{name}: {' '.join(str(value).split())}")
    return f"[{' · '.join(parts)}]"


def pdf_library() -> str:
    """The library that reads PDFs' text for the configured backend, with its
    version: an upgrade of it changes the parse as a Docling upgrade does."""
    package = "pypdfium2" if settings().pdf_backend == "pypdfium2" else "docling-parse"
    return f"{package} {version(package)}"


def _reader(suffix: str) -> str:
    # The PDF backend, its library's version and the table reader change the
    # parse of PDFs (also as email attachments).
    reader = ""
    if suffix.lower() in {".pdf", ".eml"}:
        reader += f"pdf_backend:{settings().pdf_backend}:{pdf_library()}"
        if settings().table_vlm:
            reader += f"table_vlm:{settings().table_vlm_model}:{tables.READER_VERSION}"
    return reader


def file_hash(path: Path) -> str:
    """SHA-256 of a file, read in blocks."""
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def _key(content_hash: str, suffix: str) -> str:
    """The parse cache's key: the file's SHA-256 (as stored with a pushed
    version, so a parse is found without the file: lancy.originals) with the
    parser's versions."""
    return _digest(content_hash, _parser(suffix))


def _parser(suffix: str) -> str:
    return f"{version('docling')}:{_reader(suffix)}"


def _digest(content_hash: str, parser: str) -> str:
    return hashlib.sha256(f"{content_hash}:{parser}".encode()).hexdigest()


def _cache_key(path: Path) -> str:
    return _key(file_hash(path), path.suffix)


def _legacy_key(path: Path) -> str:
    """The key before Lancy 0.11: a hash over the file's bytes themselves."""
    return hashlib.sha256(path.read_bytes() + version("docling").encode() + _reader(path.suffix).encode()).hexdigest()


def _entry(cache_dir: Path, path: Path, content_hash: str | None) -> Path:
    """The cache entry of a file, by its hash when known. An entry under the
    key from before 0.11 is renamed to the new key, while the file is there
    to compute the old one."""
    entry = cache_dir / f"{_key(content_hash or file_hash(path), path.suffix)}.json"
    if not entry.exists() and path.is_file():
        legacy = cache_dir / f"{_legacy_key(path)}.json"
        if legacy.exists():
            legacy.replace(entry)
    return entry


def _from_cache(data: dict) -> ParseResult:
    return ParseResult(
        parts=[
            Part(DoclingDocument.model_validate(p["doc"]), attachment=p["attachment"], envelope=p["envelope"])
            for p in data["parts"]
        ],
        skipped=data["skipped"],
    )


def cached(path: Path, content_hash: str | None = None) -> ParseResult | None:
    """The file's parse from the parse cache, or None when it is not there
    (never parses: the API reads what the ingest parsed). With its
    `content_hash`, the file itself need not be there: only its suffix
    counts. Blocking."""
    cache_dir = settings().parse_cache_dir
    if cache_dir is None or (content_hash is None and not path.is_file()):
        return None
    entry = _entry(cache_dir, path, content_hash)
    return _from_cache(json.loads(entry.read_text())) if entry.exists() else None


def is_cached(path: Path, content_hash: str) -> bool:
    """Whether the parse cache holds the parse of a file with this hash and
    `path`'s suffix (the file need not be there). Blocking."""
    cache_dir = settings().parse_cache_dir
    return cache_dir is not None and _entry(cache_dir, path, content_hash).exists()


def with_parse(files: set[tuple[str, str]]) -> set[tuple[str, str]]:
    """Those of the files (SHA-256, suffix) whose parse the cache holds; the
    files need not be there. Blocking."""
    cache_dir = settings().parse_cache_dir
    if cache_dir is None:
        return set()
    # The parser's versions looked up once per suffix: slow, and there may be thousands of files.
    parsers = {suffix: _parser(suffix) for _, suffix in files}
    return {(h, suffix) for h, suffix in files if (cache_dir / f"{_digest(h, parsers[suffix])}.json").exists()}


def parse(path: Path, content_hash: str | None = None) -> ParseResult:
    """Convert a file into one or more Docling documents, through the parse
    cache when one is configured. Blocking.

    The cache holds Docling's lossless JSON per file content and Docling
    version, so changing chunking or indexing settings re-chunks without
    re-parsing. With the file's `content_hash` (a pushed version's), a parse
    in the cache is read without the file.
    """
    cache_dir = settings().parse_cache_dir
    if cache_dir is None:
        return _parse(path)
    entry = _entry(cache_dir, path, content_hash)
    if entry.exists():
        return _from_cache(json.loads(entry.read_text()))
    result = _parse(path)
    cache_dir.mkdir(parents=True, exist_ok=True)
    data = {
        "parts": [
            {"doc": p.doc.export_to_dict(), "attachment": p.attachment, "envelope": p.envelope} for p in result.parts
        ],
        "skipped": result.skipped,
    }
    # Written whole, then renamed, so an interrupted run leaves no partial entry.
    tmp = entry.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(entry)
    return result


def _parse(path: Path) -> ParseResult:
    result = ParseResult([])
    result.parts.append(Part(_convert(path, result)))
    if path.suffix.lower() != ".eml":
        return result

    msg = message_from_bytes(path.read_bytes(), policy=policy.default)
    with tempfile.TemporaryDirectory() as tmp:
        for i, attachment in enumerate(msg.iter_attachments()):
            payload = attachment.get_content()
            # A forwarded email often comes without a file name.
            name = attachment.get_filename() or (f"message-{i + 1}.eml" if isinstance(payload, EmailMessage) else None)
            if not name:
                raise ValueError(f"{path.name}: attachment without a filename")
            if Path(name).suffix.lower() in _IMAGE_SUFFIXES:
                result.skipped.append(name)
                continue
            # A folder per attachment: two attachments of one name do not meet,
            # and a name such as ".." stays a file in it.
            base = Path(name).name
            target = Path(tmp) / str(i) / (base if base not in ("", ".", "..") else f"attachment-{i + 1}")
            target.parent.mkdir()
            if isinstance(payload, EmailMessage):
                payload = payload.as_bytes()
            target.write_bytes(payload if isinstance(payload, bytes) else payload.encode())
            result.parts.append(Part(_convert(target, result), attachment=name, envelope=_envelope(msg, name)))
    return result


_KEEP_CONTROLS = {"\t", "\n", "\r"}


def _clean_text(text: str, counts: Counter) -> str:
    nfc = unicodedata.normalize("NFC", text)
    counts["nfc_changed"] += nfc != text
    out = []
    for ch in nfc:
        if unicodedata.category(ch) == "Cc" and ch not in _KEEP_CONTROLS:
            counts["controls_removed"] += 1
            continue
        if unicodedata.category(ch) == "Co":
            counts["private_use"] += 1
        elif ch == "�":
            counts["replacement_chars"] += 1
        out.append(ch)
    return "".join(out)


def clean(result: ParseResult) -> dict[str, int]:
    """Character clean-up on Docling's output, in place: NFC (Docling returns
    decomposed umlauts from some PDFs and emails, which keyword search does not
    match against composed ones) and control characters removed (some fonts
    decode unmappable glyphs to them). Private-use glyphs (icon and bullet
    fonts) and U+FFFD (undecodable characters) stay and are counted: they
    mark text that may be damaged. The parse cache keeps Docling's output
    unchanged. Returns the counts."""
    counts: Counter = Counter()
    for part in result.parts:
        for item in part.doc.texts:
            item.text = _clean_text(item.text, counts)
        for table in part.doc.tables:
            for cell in table.data.table_cells:
                cell.text = _clean_text(cell.text, counts)
    return {k: v for k, v in counts.items() if v}


def _pages(chunk) -> tuple[int | None, int | None]:
    pages = [p.page_no for item in chunk.meta.doc_items for p in item.prov]
    return (min(pages), max(pages)) if pages else (None, None)


def boxes(chunk, doc: DoclingDocument) -> list[dict]:
    """Where the chunk's items sit on the pages, for the citation viewer: per
    item and page, the page number and the box as fractions of the page
    ([left, top, right, bottom], origin top left), so it scales to any
    rendering. Empty for formats without pages (DOCX, XLSX, email body)."""
    out = []
    for item in chunk.meta.doc_items:
        for p in item.prov:
            page = doc.pages.get(p.page_no)
            if page is None or not page.size.width or not page.size.height:
                continue
            b = p.bbox.to_top_left_origin(page.size.height).normalized(page.size)
            out.append({"page": p.page_no, "box": [round(v, 4) for v in (b.l, b.t, b.r, b.b)]})
    return out


# Raised whenever Lancy's own chunking changes what it writes for the same
# parse (the chunk text, the document's name, the fields): part of the ingest
# profile, so the versions indexed before count as stale.
CHUNK_FORMAT = 2


def profile() -> dict:
    """What an indexed document's chunks and embeddings depend on: the
    parser and chunker versions, the parse and chunk settings, the embedder.
    A version indexed under another profile is stale (`profile_id`)."""
    s = settings()
    return {
        "docling": version("docling"),
        "docling_core": version("docling-core"),
        "chunk_format": CHUNK_FORMAT,
        "chunk_max_tokens": s.chunk_max_tokens,
        "tokenizer": s.tokenizer,
        "pdf_backend": s.pdf_backend,
        "pdf_library": pdf_library(),
        "table_reader": f"{s.table_vlm_model}:{tables.READER_VERSION}" if s.table_vlm else None,
        "embed_model": s.embed_model,
        "embed_doc_title": s.embed_doc_title,
    }


def profile_id(p: dict) -> str:
    """A short, stable ID of a profile, for comparing."""
    return hashlib.sha256(json.dumps(p, sort_keys=True).encode()).hexdigest()[:12]


def doc_title(doc: str, title: str | None = None) -> str:
    """The document's name for keyword search (a field of its own, boosted),
    the embedding, the reranker and the LLM: the title the DMS pushed (or a
    corpus manifest names) when there is one, with the file name after it,
    since DMS file names often carry the document number; else the file
    name. The file name as words: underscores split the parts of DMS file
    names, and keyword search should match each of them."""
    name = Path(doc).stem.replace("_", " ")
    title = " ".join(str(title or "").split())
    if not title:
        return name
    return title if title.casefold() == name.casefold() else f"{title} ({name})"


def part_language(texts) -> str | None:
    """ISO 639-1 code of the language a part is written in, from its chunks'
    texts; None for a part without text."""
    text = " ".join(texts)
    return language.detect(text) if text.strip() else None


def chunk(result: ParseResult, kb: str, doc: str, meta: dict | None = None) -> list[Document]:
    """Chunk every part; `doc` is the corpus-relative path of the source file,
    or the intake path of a pushed one. `meta` goes on every chunk (the DMS
    fields of a pushed document, a corpus manifest's); its `title` names the
    document (`doc_title`). Blocking."""
    chunker = _chunker()
    title = doc_title(doc, (meta or {}).get("title"))
    documents = []
    for part in result.parts:
        chunks = list(chunker.chunk(part.doc))
        # Detected over the part's whole text: a single chunk (a table, a
        # list of part numbers) is often too short to tell.
        detected = part_language(c.text for c in chunks)
        for i, c in enumerate(chunks):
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
                        "doc_title": title,
                        "attachment": part.attachment,
                        # Groups chunks for neighbour expansion: chunk_index
                        # restarts per attachment, and the message's part is "".
                        "part": part.attachment or "",
                        "chunk_index": i,
                        # Counted with the embedder's tokenizer (the reranker is
                        # the same Qwen3 family); feeds the KB statistics and the
                        # size checks.
                        "tokens": chunker.tokenizer.count_tokens(text),
                        "chars": len(text),
                        "headings": c.meta.headings or [],
                        "page_start": page_start,
                        "page_end": page_end,
                        "boxes": boxes(c, part.doc),
                        # The Docling items the chunk is made of (`#/texts/12`),
                        # for the citation viewer's view of the parsed document.
                        "refs": [item.self_ref for item in c.meta.doc_items],
                        # Lancy's own, beside the `language` a DMS pushes.
                        "detected_language": detected,
                        **(meta or {}),
                    },
                )
            )
    return documents
