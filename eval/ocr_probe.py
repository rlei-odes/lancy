"""OCR-model probe for the parser comparison: tables or pages read by a VLM on vLLM.

    # in the backend environment, next to a vLLM instance serving the model:
    python ocr_probe.py tables --files files.txt --root /corpus --url http://vllm-ocr:8000/v1 \
        --model paddleocr-vl --prompt "Table Recognition:" --out probe-paddle.json
    python ocr_probe.py pages --files files.txt --root /corpus --url http://vllm-ocr:8000/v1 \
        --model lightonocr --out probe-lighton.json

`tables`: Docling's standard pipeline (through the parse cache) finds the tables
and their boxes; each table is cropped from the rendered page and read by the
model. Text outside tables stays as Docling read it, so the result is what a
table reader inside the standard pipeline would give, boxes kept. `pages`: every
page is read whole. Both record the time per request and write the format of
parser_compare.py, so its `score` command applies (a "chunk" here is one table or
one page as the model returned it).
"""

import argparse
import base64
import io
import json
import re
import time
from pathlib import Path

import httpx

# Cell and row tokens of OTSL (PaddleOCR-VL's table output) and HTML tables,
# turned into Markdown-like rows so that quotes spanning cells can match.
_OTSL_CELL = re.compile(r"<(fcel|ecel|lcel|ucel|xcel)>")
_HTML_CELL = re.compile(r"</t[dh]>", re.I)
_HTML_ROW = re.compile(r"</tr>", re.I)
_TAG = re.compile(r"<[^>]+>")
RENDER_SCALE = 2.0
CROP_PAD_PT = 4


def to_rows(text: str) -> str:
    text = _OTSL_CELL.sub(" | ", text).replace("<nl>", "\n")
    text = _HTML_ROW.sub("\n", _HTML_CELL.sub(" | ", text))
    return _TAG.sub("", text)


def _image_url(image) -> str:
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _read(client: httpx.Client, args: argparse.Namespace, image) -> tuple[str, float]:
    content = [{"type": "image_url", "image_url": {"url": _image_url(image)}}]
    if args.prompt:
        content.append({"type": "text", "text": args.prompt})
    t0 = time.monotonic()
    resp = client.post(
        "/chat/completions",
        json={"model": args.model, "messages": [{"role": "user", "content": content}],
              "max_tokens": args.max_tokens, "temperature": 0},
    )
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"], time.monotonic() - t0


def run(args: argparse.Namespace) -> None:
    import pypdfium2

    from lancy import parsing

    files = [line for line in Path(args.files).read_text().splitlines() if line.strip()]
    out: dict = {"variant": f"{args.model}-{args.cmd}", "files": {}}
    with httpx.Client(base_url=args.url, timeout=args.timeout) as client:
        for n, rel in enumerate(files, 1):
            path = Path(args.root) / rel
            pdf = pypdfium2.PdfDocument(path)
            t_doc = time.monotonic()
            pieces: list[str] = []
            request_s: list[float] = []
            if args.cmd == "tables":
                doc = parsing.parse(path).parts[0].doc
                pieces = [t.text for t in doc.texts]
                for table in doc.tables:
                    for prov in table.prov:
                        page = doc.pages[prov.page_no]
                        box = prov.bbox.to_top_left_origin(page.size.height)
                        image = pdf[prov.page_no - 1].render(scale=RENDER_SCALE).to_pil().crop(
                            tuple(int(v * RENDER_SCALE) for v in (
                                max(box.l - CROP_PAD_PT, 0), max(box.t - CROP_PAD_PT, 0),
                                min(box.r + CROP_PAD_PT, page.size.width), min(box.b + CROP_PAD_PT, page.size.height),
                            ))
                        )
                        text, s = _read(client, args, image)
                        pieces.append(to_rows(text))
                        request_s.append(round(s, 1))
            else:
                for i in range(len(pdf)):
                    text, s = _read(client, args, pdf[i].render(scale=RENDER_SCALE).to_pil())
                    pieces.append(to_rows(text))
                    request_s.append(round(s, 1))
            seconds = round(time.monotonic() - t_doc, 1)
            out["files"][rel] = {"status": "success", "seconds": seconds, "request_seconds": request_s,
                                 "markdown": "\n\n".join(pieces), "chunks": pieces}
            # Position only, no file name: the private corpus's names stay out of logs.
            print(f"[{n}/{len(files)}] {len(request_s)} requests, {seconds}s "
                  f"(per request: median {sorted(request_s)[len(request_s) // 2] if request_s else 0}s, "
                  f"max {max(request_s, default=0)}s)", flush=True)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["tables", "pages"])
    ap.add_argument("--files", required=True)
    ap.add_argument("--root", required=True)
    ap.add_argument("--url", required=True, help="OpenAI-compatible base URL of the vLLM instance")
    ap.add_argument("--model", required=True, help="served model name")
    ap.add_argument("--prompt", default="")
    ap.add_argument("--max-tokens", type=int, default=4096)
    ap.add_argument("--timeout", type=float, default=600)
    ap.add_argument("--out", required=True)
    run(ap.parse_args())


if __name__ == "__main__":
    main()
