"""Parser comparison: how much golden-set evidence survives each Docling setup.

    # in the backend environment (the Spark worker image, for the VLM setups):
    python parser_compare.py parse --files files.txt --root /corpus --variant v2 --out parsed-v2.json
    # in the eval environment:
    python parser_compare.py score golden/dms.yaml parsed-*.json

`parse` converts each listed PDF (paths relative to --root) with one Docling
setup and stores per file the Markdown export, the chunks (Lancy's chunker
settings) and the conversion time. `score` checks every evidence quote of the
golden set on those files, normalized as in score.py: in the Markdown (the
parser kept the text), and inside one chunk (the chunker kept it together).
Results per question type; `table` is the criterion of the comparison.
"""

import argparse
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

VARIANTS = {
    "default": "standard pipeline, TableFormer v1 (accurate)",
    "v2": "standard pipeline, TableFormer v2",
    "nomatch": "standard pipeline, TableFormer v1 without cell matching",
    "granite-tables": "standard pipeline, Granite Vision 4.1 for table regions",
    "granite-docling": "VLM pipeline, granite-docling-258M per page",
}


def _converter(variant: str):
    from docling.datamodel import pipeline_options as po
    from docling.datamodel import vlm_model_specs
    from docling.datamodel.base_models import InputFormat
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from docling.pipeline.vlm_pipeline import VlmPipeline

    match variant:
        case "default":
            options = po.PdfPipelineOptions()
        case "v2":
            options = po.PdfPipelineOptions(table_structure_options=po.TableStructureV2Options())
        case "nomatch":
            options = po.PdfPipelineOptions(table_structure_options=po.TableStructureOptions(do_cell_matching=False))
        case "granite-tables":
            options = po.PdfPipelineOptions(table_structure_options=po.GraniteVisionTableStructureOptions())
        case "granite-docling":
            vlm = po.VlmPipelineOptions(vlm_options=vlm_model_specs.GRANITEDOCLING_TRANSFORMERS)
            return DocumentConverter(
                format_options={InputFormat.PDF: PdfFormatOption(pipeline_cls=VlmPipeline, pipeline_options=vlm)}
            )
        case _:
            raise ValueError(f"unknown variant {variant!r}")
    return DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})


def parse(args: argparse.Namespace) -> None:
    from lancy import parsing

    converter = _converter(args.variant)
    files = [line for line in Path(args.files).read_text().splitlines() if line.strip()]
    out: dict[str, dict] = {"variant": args.variant, "files": {}}
    for n, rel in enumerate(files, 1):
        # Position only, no file name: the private corpus's names stay out of logs.
        print(f"[{n}/{len(files)}] started", flush=True)
        t0 = time.monotonic()
        result = converter.convert(Path(args.root) / rel, raises_on_error=False)
        seconds = round(time.monotonic() - t0, 1)
        entry: dict = {"status": result.status.value, "seconds": seconds}
        tables = 0
        if result.document is not None and result.status.value in ("success", "partial_success"):
            doc = result.document
            tables = len(doc.tables)
            entry["markdown"] = doc.export_to_markdown(compact_tables=True, escape_html=False)
            entry["chunks"] = [c.content for c in parsing.chunk(parsing.ParseResult([parsing.Part(doc)]), "x", rel)]
        out["files"][rel] = entry
        print(f"[{n}/{len(files)}] {result.status.value} {seconds}s, {tables} tables", flush=True)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False))


def score(args: argparse.Namespace) -> None:
    import yaml

    sys.path.insert(0, str(Path(__file__).parent))
    from score import normalize

    golden = yaml.safe_load(Path(args.golden).read_text())
    runs = [json.loads(Path(p).read_text()) for p in args.parsed]
    print(f"| variant | quotes | in Markdown | in one chunk | `table`: in one chunk | seconds |")
    print("|---|---|---|---|---|---|")
    for run in runs:
        files = run["files"]
        totals = defaultdict(lambda: [0, 0, 0])  # type -> [quotes, in markdown, in one chunk]
        for q in golden["questions"]:
            for group in q.get("evidence", []):
                for item in group["any_of"]:
                    entry = files.get(item["doc"].removeprefix(args.strip_prefix))
                    if entry is None:
                        continue
                    quote = normalize(item["quote"])
                    md = quote in normalize(entry.get("markdown", ""))
                    ch = any(quote in normalize(c) for c in entry.get("chunks", []))
                    for key in (q["type"], "all"):
                        totals[key][0] += 1
                        totals[key][1] += md
                        totals[key][2] += ch
        a, t = totals["all"], totals.get("table", [0, 0, 0])
        secs = sum(e["seconds"] for e in files.values())
        failed = sum(1 for e in files.values() if e["status"] != "success")
        print(
            f"| {run['variant']} | {a[0]} | {a[1]} | {a[2]} | {t[2]}/{t[0]} | {secs:.0f}"
            f"{f' ({failed} not success)' if failed else ''} |"
        )
    if args.by_type:
        for run in runs:
            print(f"\n{run['variant']} by type (in one chunk / quotes):")
            files = run["files"]
            per = defaultdict(lambda: [0, 0])
            for q in golden["questions"]:
                for group in q.get("evidence", []):
                    for item in group["any_of"]:
                        entry = files.get(item["doc"].removeprefix(args.strip_prefix))
                        if entry is None:
                            continue
                        quote = normalize(item["quote"])
                        per[q["type"]][0] += any(quote in normalize(c) for c in entry.get("chunks", []))
                        per[q["type"]][1] += 1
            print("  " + ", ".join(f"{k} {v[0]}/{v[1]}" for k, v in sorted(per.items())))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("parse")
    p.add_argument("--files", required=True, help="one corpus-relative path per line")
    p.add_argument("--root", required=True)
    p.add_argument("--variant", required=True, choices=VARIANTS)
    p.add_argument("--out", required=True)
    s = sub.add_parser("score")
    s.add_argument("golden")
    s.add_argument("parsed", nargs="+")
    s.add_argument("--strip-prefix", default="", help="removed from golden doc paths to match the parsed files")
    s.add_argument("--by-type", action="store_true")
    args = ap.parse_args()
    {"parse": parse, "score": score}[args.cmd](args)


if __name__ == "__main__":
    main()
