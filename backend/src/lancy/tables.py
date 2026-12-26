"""PaddleOCR-VL as Docling's table-structure model, served by vLLM.

Docling's standard pipeline places text-layer words into the cells TableFormer
predicts, and loses text in dense tables (ISO 27001 Annex A: long control texts
cut off, cells dropped from the grid). Here a VLM reads each table region
Docling's layout model found and returns the whole grid with its text as OTSL,
the format Docling's own VLM table model (Granite Vision) produces. The model
plugs into Docling through its `table_structure_engines` entry point, so page
assembly builds the `TableItem` as usual, with the layout cluster's page and
box as provenance. Cells carry no boxes of their own. Where the VLM's words
differ from the text layer's words in the table region, the text layer's are
taken (see `_reconcile`).

TableFormer runs first and stays the result for a table the VLM does not read
completely (output cut at the token limit, no grid parsed); those tables are
counted. An unreachable or failing VLM endpoint raises.
"""

import base64
import io
import logging
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from difflib import get_close_matches
from pathlib import Path
from typing import ClassVar

import httpx
import pypdfium2
from docling.datamodel.accelerator_options import AcceleratorOptions
from docling.datamodel.base_models import Page, Table, TableStructurePrediction
from docling.datamodel.document import ConversionResult
from docling.datamodel.pipeline_options import TableStructureOptions
from docling.exceptions import OperationNotAllowed
from docling.models.stages.table_structure.table_structure_model import TableStructureModel
from docling.utils.locks import pypdfium2_lock
from docling.utils.otsl import parse_otsl_output
from docling.utils.profiling import ProfilingItem, ProfilingScope
from docling.utils.text_normalization import normalize_extracted_text
from docling_core.types.doc.page import TextCellUnit
from PIL import Image

logger = logging.getLogger(__name__)

# Part of the parse cache key: raise it when a change here changes the output.
READER_VERSION = 3
# PaddleOCR-VL's task prompt for tables; it answers in OTSL.
PROMPT = "Table Recognition:"
# Crop as in the parser comparison (eval/ocr_probe.py): page rendered at scale
# 2, table box padded by 4 points.
RENDER_SCALE = 2.0
CROP_PAD_PT = 4.0
# Output limit per table, within the instance's --max-model-len (16384) next to
# the image tokens; lower for regions with little text (`_max_tokens`).
MAX_TOKENS = 8192

# Keys in ConversionResult.timings: seconds per VLM request; seconds the step
# adds per page batch (cropping plus the concurrent requests; TableFormer runs
# either way); tables that kept TableFormer's result and words taken from the
# text layer (counts only).
TIMING_KEY = "table_vlm"
WALL_KEY = "table_vlm_wall"
FALLBACK_KEY = "table_vlm_fallback"
FIXED_KEY = "table_vlm_fixed"

# The PDF under conversion: its pages read so far and in all; None between
# conversions. The table model is the last to see each page, on a thread of
# Docling's, and a process converts one file at a time (the ingest worker
# reports it as the job's progress).
pages_read: tuple[int, int] | None = None


class VlmTableOptions(TableStructureOptions):
    """TableFormer's options plus the VLM endpoint."""

    kind: ClassVar[str] = "lancy_vlm_table"
    base_url: str
    model: str
    timeout_s: float


class VlmTableModel(TableStructureModel):
    def __init__(
        self,
        enabled: bool,
        artifacts_path: Path | None,
        options: VlmTableOptions,
        accelerator_options: AcceleratorOptions,
        enable_remote_services: bool = False,
    ):
        super().__init__(enabled, artifacts_path, options, accelerator_options)
        self.vlm_options = options
        if enabled and not enable_remote_services:
            raise OperationNotAllowed("the VLM table model needs pipeline_options.enable_remote_services=True")

    @classmethod
    def get_options_type(cls) -> type[VlmTableOptions]:
        return VlmTableOptions

    def predict_tables(self, conv_res: ConversionResult, pages: Sequence[Page]) -> Sequence[TableStructurePrediction]:
        pages = list(pages)
        predictions = self._predict(conv_res, pages)
        global pages_read
        pages_read = ((pages_read[0] if pages_read else 0) + len(pages), conv_res.input.page_count)
        return predictions

    def _predict(self, conv_res: ConversionResult, pages: list[Page]) -> Sequence[TableStructurePrediction]:
        predictions = super().predict_tables(conv_res, pages)
        if not self.enabled:
            return predictions
        jobs = [
            (page, table) for page, prediction in zip(pages, predictions) for table in prediction.table_map.values()
        ]
        if not jobs:
            return predictions
        # Rendered one after another, read concurrently so that vLLM batches
        # the requests.
        t0 = time.monotonic()
        images = _crops(conv_res, jobs)
        layers = [_layer_words(page, table) for page, table in jobs]
        with ThreadPoolExecutor(max_workers=len(images)) as pool:
            answers = list(pool.map(self._read, images, [_max_tokens(layer) for layer in layers]))

        timing = conv_res.timings.setdefault(TIMING_KEY, ProfilingItem(scope=ProfilingScope.DOCUMENT))
        wall = conv_res.timings.setdefault(WALL_KEY, ProfilingItem(scope=ProfilingScope.DOCUMENT))
        wall.times.append(time.monotonic() - t0)
        fallback = conv_res.timings.setdefault(FALLBACK_KEY, ProfilingItem(scope=ProfilingScope.DOCUMENT))
        fixed = conv_res.timings.setdefault(FIXED_KEY, ProfilingItem(scope=ProfilingScope.DOCUMENT))
        for (page, table), layer, (text, finish, seconds) in zip(jobs, layers, answers):
            timing.count += 1
            timing.times.append(seconds)
            otsl, cells, rows, cols = parse_otsl_output(text) if finish == "stop" else ([], [], 0, 0)
            if not cells:
                fallback.count += 1
                logger.warning(
                    "page %d, table %d: VLM output not usable (finish %s), TableFormer's cells kept",
                    page.page_no, table.id, finish,
                )
                continue
            for cell in cells:
                cell.text, n = _reconcile(normalize_extracted_text(cell.text), set(layer))
                fixed.count += n
            table.otsl_seq, table.table_cells, table.num_rows, table.num_cols = otsl, cells, rows, cols
        return predictions

    def _read(self, image_png: bytes, max_tokens: int) -> tuple[str, str, float]:
        """One table image to the VLM; returns its text, finish reason and seconds."""
        url = "data:image/png;base64," + base64.b64encode(image_png).decode()
        t0 = time.monotonic()
        resp = httpx.post(
            f"{self.vlm_options.base_url}/chat/completions",
            json={
                "model": self.vlm_options.model,
                "messages": [
                    {
                        "role": "user",
                        "content": [{"type": "image_url", "image_url": {"url": url}}, {"type": "text", "text": PROMPT}],
                    }
                ],
                "max_tokens": max_tokens,
                "temperature": 0,
            },
            timeout=self.vlm_options.timeout_s,
        )
        resp.raise_for_status()
        choice = resp.json()["choices"][0]
        return choice["message"]["content"] or "", choice["finish_reason"], time.monotonic() - t0


def _max_tokens(words: list[str]) -> int:
    """Output limit for one table. Complete tables took at most about 5 tokens
    per text-layer word in the region (every occurrence counted); a region
    with almost no text can send the model into a loop of empty cells until
    the limit, so the limit follows the text. A region without a text layer
    (a scan) gets the full limit."""
    return min(MAX_TOKENS, 512 + 16 * len(words)) if words else MAX_TOKENS


def _layer_words(page: Page, table: Table) -> list[str]:
    """The text layer's words in the table region; OCR words are no reference.
    Docling's pypdfium2 backend gives text lines only, no word cells: their
    text is split into words."""
    if page.parsed_page is None:
        return []
    unit = TextCellUnit.WORD if page.parsed_page.has_words else TextCellUnit.LINE
    cells = page.parsed_page.get_cells_in_bbox(cell_unit=unit, bbox=table.cluster.bbox)
    return [normalize_extracted_text(w) for c in cells if not c.from_ocr for w in c.text.split()]


def _reconcile(text: str, layer: set[str]) -> tuple[str, int]:
    """Take a cell's words from the text layer where the VLM's differ from them.

    The VLM reads the grid and which text belongs to which cell; the text
    layer has the exact characters. Measured on the DMS tables: words joined
    at a line wrap ("undSichtprüfung", "lassen,Lüftungsschlitze"), "gemäss" as
    "gemäß", dropped letters ("Messerrehzahl"). A word with digits is only split or joined, never
    replaced by a similar one: a number the VLM reads differently from the
    layer may be the layer's error (a wrong glyph in "160'000"). Returns the
    text and the number of corrections.
    """
    tokens = text.split()
    if not layer:
        return " ".join(tokens), 0
    similar = [w for w in layer if len(w) >= 4 and not any(ch.isdigit() for ch in w)]
    fixed = 0
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        nxt = tokens[i + 1] if i + 1 < len(tokens) else None
        # One layer word the VLM split in two.
        if nxt is not None and (tok not in layer or nxt not in layer) and tok + nxt in layer:
            tokens[i : i + 2] = [tok + nxt]
            fixed += 1
        elif tok in layer:
            pass
        # Swiss spelling: the layer writes ss.
        elif "ß" in tok and tok.replace("ß", "ss") in layer:
            tokens[i] = tok.replace("ß", "ss")
            fixed += 1
        # Two words joined where the cell's text wraps: both in the layer, or
        # the first ends in punctuation and the rest gets its own check.
        elif parts := next(
            (
                (tok[:k], tok[k:])
                for k in range(1, len(tok))
                if tok[:k] in layer and (tok[k:] in layer or tok[k - 1] in ",;:")
            ),
            None,
        ):
            tokens[i : i + 1] = list(parts)
            fixed += 1
            continue  # the second part may join the next token
        elif len(tok) >= 5 and not any(ch.isdigit() for ch in tok) and (close := get_close_matches(tok, similar, n=1, cutoff=0.8)):
            tokens[i] = close[0]
            fixed += 1
        i += 1
    return " ".join(tokens), fixed


def _crops(conv_res: ConversionResult, jobs: list[tuple[Page, Table]]) -> list[bytes]:
    """One PNG per table, cropped from the page rendered by pdfium. Docling's
    default PDF backend renders its own page image, which draws the glyphs of
    fonts not embedded in the PDF as empty boxes; the VLM then reads nothing
    and loops."""
    source = conv_res.input._backend.path_or_stream
    rendered: dict[int, Image.Image] = {}
    crops = []
    # pdfium is not thread-safe; Docling's other pdfium users take this lock.
    with pypdfium2_lock:
        pdf = pypdfium2.PdfDocument(source.getvalue() if isinstance(source, io.BytesIO) else source)
        try:
            for page, table in jobs:
                assert page.size is not None
                if page.page_no not in rendered:
                    rendered[page.page_no] = pdf[page.page_no - 1].render(scale=RENDER_SCALE).to_pil()
                box = table.cluster.bbox.to_top_left_origin(page.size.height)
                image = rendered[page.page_no].crop(
                    tuple(
                        int(v * RENDER_SCALE)
                        for v in (
                            max(box.l - CROP_PAD_PT, 0),
                            max(box.t - CROP_PAD_PT, 0),
                            min(box.r + CROP_PAD_PT, page.size.width),
                            min(box.b + CROP_PAD_PT, page.size.height),
                        )
                    )
                )
                buf = io.BytesIO()
                image.save(buf, format="PNG")
                crops.append(buf.getvalue())
        finally:
            pdf.close()
    return crops


def table_structure_engines() -> dict:
    """Docling plugin hook (entry point group `docling`)."""
    return {"table_structure_engines": [VlmTableModel]}
