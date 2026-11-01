"""Render the synthetic DMS corpus from its sources.

Usage: python render_dms.py [--src corpus_src/dms] [--out corpus]

Sources:
- `*.md` with YAML front matter → PDF, DOCX or scanned PDF (`format: pdf | docx | scan`)
- `*.xlsx.yaml` → XLSX
- `*.eml.yaml` → EML, with attachments rendered from `attachments/`

Markdown subset: `#`/`##`/`###` headings, paragraphs, `- ` and `1. ` lists, pipe
tables, `**bold**`, `> ` notices, `![caption](photo:seed)` images, `<<<pagebreak>>>`.

Writes `<out>/<subset>.manifest.yaml` beside the corpus folder: per document its metadata and source,
which the label checker uses for scanned PDFs (they have no text layer).
"""

import argparse
import datetime as dt
import io
import os
import random
import re
import tempfile
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from pathlib import Path

import docx
import openpyxl
import yaml
from docx.shared import Cm, Pt
from fpdf import FPDF
from fpdf.fonts import FontFace
from openpyxl.styles import Alignment, Font, PatternFill
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT_DIR = Path(os.environ.get("DMS_FONT_DIR", "/usr/share/fonts/dejavu"))
FIXED_DATE = dt.datetime(2026, 10, 31, 12, 0, tzinfo=dt.timezone.utc)
COMPANY = "Kandria Foodtec AG"
PAGE_WORD = {"de": "Seite", "fr": "Page", "it": "Pagina", "en": "Page"}


# ─── Markdown subset ──────────────────────────────────────────────────────────


def parse_front_matter(text: str) -> tuple[dict, str]:
    _, fm, body = text.split("---\n", 2)
    return yaml.safe_load(fm), body


def parse_blocks(body: str) -> list[tuple]:
    """Blocks: ("h", level, text) ("p", text) ("ul", items) ("ol", items) ("table", rows)
    ("note", text) ("img", caption, seed) ("pagebreak",)."""
    blocks: list[tuple] = []
    lines = body.strip("\n").split("\n")
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        if not line.strip():
            i += 1
        elif line.strip() == "<<<pagebreak>>>":
            blocks.append(("pagebreak",))
            i += 1
        elif m := re.match(r"^(#{1,3}) (.*)", line):
            blocks.append(("h", len(m.group(1)), m.group(2)))
            i += 1
        elif m := re.match(r"^!\[(.*)\]\(photo:(.*)\)$", line):
            blocks.append(("img", m.group(1), m.group(2)))
            i += 1
        elif line.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-+:?", c) for c in cells):
                    rows.append(cells)
                i += 1
            blocks.append(("table", rows))
        elif re.match(r"^(- |\d+\. )", line):
            kind = "ul" if line.startswith("- ") else "ol"
            items = []
            while i < len(lines) and re.match(r"^(- |\d+\. )", lines[i]):
                items.append(re.sub(r"^(- |\d+\. )", "", lines[i]).strip())
                i += 1
            blocks.append((kind, items))
        elif line.startswith("> "):
            text = []
            while i < len(lines) and lines[i].startswith("> "):
                text.append(lines[i][2:].strip())
                i += 1
            blocks.append(("note", " ".join(text)))
        else:
            text = []
            while i < len(lines) and lines[i].strip() and not re.match(r"^(#|\||- |\d+\. |> |!\[|<<<)", lines[i]):
                text.append(lines[i].strip())
                i += 1
            blocks.append(("p", " ".join(text)))
    return blocks


def plain(text: str) -> str:
    return text.replace("**", "")


def blocks_to_text(blocks: list[tuple]) -> str:
    """Plain text of a document, used for scans and by the label checker."""
    out = []
    for b in blocks:
        match b[0]:
            case "h" | "p" | "note":
                out.append(plain(b[-1]))
            case "ul" | "ol":
                out.extend(plain(t) for t in b[1])
            case "table":
                out.extend("  ".join(plain(c) for c in row) for row in b[1])
            case "img":
                out.append(b[1])
    return "\n".join(out)


# ─── Images ───────────────────────────────────────────────────────────────────


def photo(seed: str, size: tuple[int, int] = (800, 600)) -> Image.Image:
    """A deterministic stand-in for a photo: metallic gradient with shapes and noise."""
    rnd = random.Random(seed)
    w, h = size
    img = Image.new("RGB", size)
    base = [rnd.randint(90, 170) for _ in range(3)]
    draw = ImageDraw.Draw(img)
    for y in range(h):
        shade = int(40 * y / h)
        draw.line([(0, y), (w, y)], fill=tuple(max(0, c - shade) for c in base))
    for _ in range(rnd.randint(4, 9)):
        x0, y0 = rnd.randint(0, w - 100), rnd.randint(0, h - 100)
        x1, y1 = x0 + rnd.randint(40, 300), y0 + rnd.randint(40, 300)
        tone = rnd.randint(150, 235)
        draw.ellipse([x0, y0, x1, y1], fill=(tone, tone, tone - rnd.randint(0, 30)))
    for _ in range(rnd.randint(10, 30)):
        x, y = rnd.randint(0, w), rnd.randint(0, h)
        draw.polygon([(x, y), (x + rnd.randint(3, 12), y + rnd.randint(2, 8)), (x + rnd.randint(-6, 6), y + rnd.randint(4, 14))], fill=(60, 60, 65))
    return img.filter(ImageFilter.GaussianBlur(1.2))


def photo_bytes(seed: str, fmt: str = "JPEG") -> bytes:
    buf = io.BytesIO()
    photo(seed).save(buf, fmt, quality=85)
    return buf.getvalue()


# ─── PDF ──────────────────────────────────────────────────────────────────────


class DmsPdf(FPDF):
    def __init__(self, meta: dict):
        super().__init__(format="A4")
        self.meta = meta
        self.add_font("DejaVu", "", FONT_DIR / "DejaVuSans.ttf")
        self.add_font("DejaVu", "B", FONT_DIR / "DejaVuSans-Bold.ttf")
        self.add_font("DejaVu", "I", FONT_DIR / "DejaVuSans-Oblique.ttf")
        self.set_creation_date(FIXED_DATE)
        self.set_title(meta["title"])
        self.set_author(COMPANY)
        self.set_auto_page_break(True, margin=20)
        self.set_margins(20, 22, 20)

    def header(self):
        self.set_font("DejaVu", "B", 9)
        self.cell(0, 5, COMPANY, new_x="LMARGIN")
        self.set_font("DejaVu", "", 9)
        self.cell(0, 5, f"{self.meta['doc_no']} · Rev. {self.meta['revision']}", align="R", new_x="LMARGIN", new_y="NEXT")
        self.line(20, 18, 190, 18)
        self.ln(6)

    def footer(self):
        self.set_y(-14)
        self.set_font("DejaVu", "", 8)
        word = PAGE_WORD[self.meta["lang"]]
        self.cell(0, 5, f"{self.meta['title']} · {word} {self.page_no()}/{{nb}}", align="C")


def render_pdf(meta: dict, blocks: list[tuple], path: Path) -> None:
    pdf = DmsPdf(meta)
    pdf.alias_nb_pages()
    pdf.add_page()
    pdf.set_font("DejaVu", "B", 16)
    pdf.multi_cell(0, 8, meta["title"], align="L", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    for b in blocks:
        match b[0]:
            case "h":
                size = {1: 13, 2: 11.5, 3: 10.5}[b[1]]
                pdf.ln(3)
                pdf.set_font("DejaVu", "B", size)
                pdf.multi_cell(0, 6, b[2], align="L", new_x="LMARGIN", new_y="NEXT")
                pdf.ln(1)
            case "p":
                pdf.set_font("DejaVu", "", 10)
                pdf.multi_cell(0, 5, b[1], markdown=True, new_x="LMARGIN", new_y="NEXT")
                pdf.ln(2)
            case "ul" | "ol":
                pdf.set_font("DejaVu", "", 10)
                for n, item in enumerate(b[1], start=1):
                    bullet = "•" if b[0] == "ul" else f"{n}."
                    pdf.cell(7, 5, bullet)
                    pdf.multi_cell(0, 5, item, markdown=True, new_x="LMARGIN", new_y="NEXT")
                pdf.ln(2)
            case "note":
                pdf.set_font("DejaVu", "B", 10)
                pdf.set_fill_color(255, 243, 205)
                pdf.multi_cell(0, 5.5, plain(b[1]), border=1, fill=True, padding=2, new_x="LMARGIN", new_y="NEXT")
                pdf.set_fill_color(255, 255, 255)
                pdf.ln(3)
            case "table":
                pdf.set_font("DejaVu", "", 8.5)
                with pdf.table(
                    line_height=4.6,
                    text_align="LEFT",
                    headings_style=FontFace(emphasis="BOLD", fill_color=(225, 230, 235)),
                    padding=1.2,
                ) as table:
                    for row in b[1]:
                        r = table.row()
                        for cell in row:
                            r.cell(plain(cell))
                pdf.ln(3)
            case "img":
                buf = io.BytesIO(photo_bytes(b[2]))
                pdf.image(buf, w=110)
                pdf.set_font("DejaVu", "I", 8.5)
                pdf.multi_cell(0, 4.5, b[1], new_x="LMARGIN", new_y="NEXT")
                pdf.ln(2)
            case "pagebreak":
                pdf.add_page()
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))


# ─── Scanned PDF ──────────────────────────────────────────────────────────────


def render_scan(meta: dict, blocks: list[tuple], path: Path) -> None:
    """Image-only PDF: the text drawn on a slightly rotated, noisy page; no text layer."""
    rnd = random.Random(meta["doc_no"])
    font = ImageFont.truetype(str(FONT_DIR / "DejaVuSansMono.ttf"), 19)
    bold = ImageFont.truetype(str(FONT_DIR / "DejaVuSans-Bold.ttf"), 26)
    lines: list[tuple[str, ImageFont.FreeTypeFont]] = [(meta["title"], bold), ("", font)]
    for b in blocks:
        if b[0] == "table":
            widths = [max(len(plain(r[c])) for r in b[1] if c < len(r)) for c in range(len(b[1][0]))]
            for row in b[1]:
                lines.append(("  ".join(plain(c).ljust(widths[n]) for n, c in enumerate(row)), font))
        elif b[0] in ("ul", "ol"):
            lines.extend((f"- {plain(t)}", font) for t in b[1])
        elif b[0] == "h":
            lines.append((plain(b[2]), bold))
        elif b[0] in ("p", "note"):
            words, cur = plain(b[-1]).split(), ""
            for w in words:
                if len(cur) + len(w) > 95:
                    lines.append((cur, font))
                    cur = w
                else:
                    cur = f"{cur} {w}".strip()
            lines.append((cur, font))
        lines.append(("", font))

    pages, page_lines = [], 62
    for start in range(0, len(lines), page_lines):
        img = Image.new("L", (1240, 1754), 247)
        draw = ImageDraw.Draw(img)
        y = 90
        for text, f in lines[start : start + page_lines]:
            draw.text((95, y), text, fill=rnd.randint(25, 55), font=f)
            y += 26
        for _ in range(2500):
            x, yy = rnd.randint(0, 1239), rnd.randint(0, 1753)
            img.putpixel((x, yy), rnd.randint(150, 220))
        img = img.rotate(rnd.uniform(-0.9, 0.9), fillcolor=240, resample=Image.BICUBIC)
        pages.append(img.filter(ImageFilter.GaussianBlur(0.6)).convert("RGB"))
    path.parent.mkdir(parents=True, exist_ok=True)
    pages[0].save(path, "PDF", resolution=150, save_all=True, append_images=pages[1:])


# ─── DOCX ─────────────────────────────────────────────────────────────────────


def add_runs(paragraph, text: str) -> None:
    for n, part in enumerate(text.split("**")):
        if part:
            paragraph.add_run(part).bold = n % 2 == 1


def render_docx(meta: dict, blocks: list[tuple], path: Path) -> None:
    d = docx.Document()
    d.core_properties.title = meta["title"]
    d.core_properties.author = COMPANY
    d.core_properties.created = FIXED_DATE.replace(tzinfo=None)
    d.core_properties.modified = FIXED_DATE.replace(tzinfo=None)
    style = d.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(10.5)
    section = d.sections[0]
    section.header.paragraphs[0].text = f"{COMPANY}\t\t{meta['doc_no']} · Rev. {meta['revision']}"
    section.footer.paragraphs[0].text = meta["title"]
    d.add_heading(meta["title"], level=0)
    for b in blocks:
        match b[0]:
            case "h":
                d.add_heading(b[2], level=b[1])
            case "p":
                add_runs(d.add_paragraph(), b[1])
            case "ul" | "ol":
                for item in b[1]:
                    add_runs(d.add_paragraph(style="List Bullet" if b[0] == "ul" else "List Number"), item)
            case "note":
                p = d.add_paragraph()
                p.add_run(plain(b[1])).bold = True
            case "table":
                rows = b[1]
                t = d.add_table(rows=len(rows), cols=len(rows[0]))
                t.style = "Table Grid"
                for r, row in enumerate(rows):
                    for c, cell in enumerate(row):
                        t.cell(r, c).text = ""
                        add_runs(t.cell(r, c).paragraphs[0], cell)
                        if r == 0:
                            for run in t.cell(r, c).paragraphs[0].runs:
                                run.bold = True
                d.add_paragraph()
            case "img":
                d.add_picture(io.BytesIO(photo_bytes(b[2])), width=Cm(11))
                d.add_paragraph().add_run(b[1]).italic = True
            case "pagebreak":
                d.add_page_break()
    path.parent.mkdir(parents=True, exist_ok=True)
    d.save(path)


# ─── XLSX ─────────────────────────────────────────────────────────────────────


def render_xlsx(src: dict, path: Path) -> None:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    wb.properties.creator = COMPANY
    wb.properties.title = src["title"]
    wb.properties.created = FIXED_DATE.replace(tzinfo=None)
    head_fill = PatternFill("solid", fgColor="DDE3EA")
    for sheet in src["sheets"]:
        ws = wb.create_sheet(sheet["name"])
        ncols = len(sheet["header"])
        row = 1
        if title := sheet.get("title"):
            ws.cell(row, 1, title).font = Font(bold=True, size=13)
            ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=ncols)
            row += 1
        for group in sheet.get("header_groups", []):  # merged group headers: [label, span]
            col = 1
            for label, span in group:
                ws.cell(row, col, label).font = Font(bold=True)
                ws.cell(row, col).fill = head_fill
                ws.cell(row, col).alignment = Alignment(horizontal="center")
                if span > 1:
                    ws.merge_cells(start_row=row, start_column=col, end_row=row, end_column=col + span - 1)
                col += span
            row += 1
        for c, h in enumerate(sheet["header"], start=1):
            ws.cell(row, c, h).font = Font(bold=True)
            ws.cell(row, c).fill = head_fill
            ws.cell(row, c).alignment = Alignment(wrap_text=True, vertical="top")
        for values in sheet["rows"]:
            row += 1
            for c, v in enumerate(values, start=1):
                ws.cell(row, c, v).alignment = Alignment(wrap_text=True, vertical="top")
        for c, width in enumerate(sheet.get("widths", [18] * ncols), start=1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(c)].width = width
        ws.freeze_panes = ws.cell(row - len(sheet["rows"]) + 1, 1)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


# ─── EML ──────────────────────────────────────────────────────────────────────

MIME = {".pdf": ("application", "pdf"), ".jpg": ("image", "jpeg"), ".xlsx": ("application", "vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ".docx": ("application", "vnd.openxmlformats-officedocument.wordprocessingml.document")}


def render_eml(src: dict, src_dir: Path, tmp_dir: Path, path: Path) -> None:
    msg = EmailMessage()
    msg["From"] = src["from"]
    msg["To"] = src["to"]
    if src.get("cc"):
        msg["Cc"] = src["cc"]
    msg["Subject"] = src["subject"]
    msg["Date"] = format_datetime(dt.datetime.fromisoformat(src["sent"]))
    msg["Message-ID"] = src.get("message_id") or make_msgid(domain=src["from"].split("@")[-1].rstrip(">"))
    if src.get("in_reply_to"):
        msg["In-Reply-To"] = src["in_reply_to"]
        msg["References"] = src["in_reply_to"]
    msg.set_content(src["body"])
    for att in src.get("attachments", []):
        if "photo" in att:
            data, name = photo_bytes(att["photo"]), att["name"]
        else:
            rendered = render_source(src_dir / att["src"], tmp_dir)
            data, name = rendered.read_bytes(), rendered.name
        maintype, subtype = MIME[Path(name).suffix.lower()]
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(msg))


# ─── Driver ───────────────────────────────────────────────────────────────────


def render_source(src_path: Path, out_root: Path) -> Path:
    """Render one source; returns the written file. Records metadata for the manifest."""
    text = src_path.read_text()
    if src_path.name.endswith(".md"):
        meta, body = parse_front_matter(text)
        blocks = parse_blocks(body)
        out = out_root / meta["out"]
        {"pdf": render_pdf, "docx": render_docx, "scan": render_scan}[meta["format"]](meta, blocks, out)
        meta["_text"] = blocks_to_text(blocks) if meta["format"] == "scan" else None
    else:
        meta = yaml.safe_load(text)
        out = out_root / meta["out"]
        if src_path.name.endswith(".xlsx.yaml"):
            render_xlsx(meta, out)
        else:
            with tempfile.TemporaryDirectory() as tmp:
                render_eml(meta, src_path.parent, Path(tmp), out)
    RENDERED[out] = meta | {"_source": src_path}
    return out


RENDERED: dict[Path, dict] = {}
MANIFEST_KEYS = ("doc_no", "title", "doc_type", "revision", "status", "lang", "date")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="corpus_src/dms")
    ap.add_argument("--out", default="corpus")
    args = ap.parse_args()
    src_root, out_root = Path(args.src), Path(args.out)

    sources = sorted(p for p in src_root.glob("*") if p.name.endswith((".md", ".xlsx.yaml", ".eml.yaml")))
    docs = []
    for src in sources:
        out = render_source(src, out_root)
        meta = RENDERED[out]
        entry = {"doc": out.relative_to(out_root).as_posix(), "source": src.relative_to(src_root.parent.parent).as_posix()}
        entry |= {k: (str(meta[k]) if k == "date" else meta[k]) for k in MANIFEST_KEYS if k in meta}
        if meta.get("_text"):
            entry["text"] = meta["_text"]
        docs.append(entry)
        print(f"{entry['doc']}")
    (out_root / f"{src_root.name}.manifest.yaml").write_text(yaml.safe_dump({"documents": docs}, allow_unicode=True, sort_keys=False, width=120))
    print(f"{len(docs)} documents rendered.")


if __name__ == "__main__":
    main()
