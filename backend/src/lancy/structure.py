"""A parsed document as the citation viewer shows it: Docling's items in
reading order, as plain blocks the frontend renders, each with its
`self_ref`, so the items a chunk is made of (`refs` on the chunk) can be
marked. Formats without pages (DOCX, XLSX, email and its attachments) are
shown this way, and a PDF as Docling read it, next to its pages.

Blocks: `heading` (level 1–6), `sheet` (an XLSX sheet's name), `text`,
`list_item` (marker, depth), `table` (rows of cells with spans, header
flags), `picture` (caption). Page headers and footers stay out, as in the
chunks, and so do empty texts and what Docling keeps below a table (the
formatted text of its cells, already in the table's rows). A paragraph with
formatted words is an inline group of several texts in Docling: it is one
block, its `refs` the group's texts.
"""

from docling_core.types.doc import (
    DocItemLabel,
    DoclingDocument,
    GroupItem,
    GroupLabel,
    ListItem,
    PictureItem,
    SectionHeaderItem,
    TableItem,
    TextItem,
    TitleItem,
)


def _table(item: TableItem) -> list[list[dict]]:
    """Rows of cells; a spanning cell appears once, at its top left."""
    rows: list[list[dict]] = []
    for r, row in enumerate(item.data.grid):
        out = []
        for c, cell in enumerate(row):
            if cell.start_row_offset_idx != r or cell.start_col_offset_idx != c:
                continue
            out.append({"text": cell.text, "rowspan": cell.row_span, "colspan": cell.col_span,
                        "header": cell.column_header or cell.row_header})
        rows.append(out)
    return rows


def _list_depth(item: ListItem, doc: DoclingDocument) -> int:
    """How deep the item's list is nested: 0 for a top-level list."""
    depth, node = -1, item.parent.resolve(doc) if item.parent else None
    while node is not None:
        if isinstance(node, GroupItem) and node.label in (GroupLabel.LIST, GroupLabel.ORDERED_LIST):
            depth += 1
        node = node.parent.resolve(doc) if node.parent else None
    return max(depth, 0)


def _inside(item, doc: DoclingDocument) -> TableItem | GroupItem | None:
    """The table or inline group the item sits in, if any."""
    node = item.parent.resolve(doc) if item.parent else None
    while node is not None:
        if isinstance(node, TableItem) or (isinstance(node, GroupItem) and node.label == GroupLabel.INLINE):
            return node
        node = node.parent.resolve(doc) if node.parent else None
    return None


def _joined(texts: list[str]) -> str:
    """An inline group's texts as one: a space between two runs, none before punctuation."""
    out = ""
    for t in texts:
        if out and t and not out[-1].isspace() and not t[0].isspace() and t[0] not in ".,;:!?)»”":
            out += " "
        out += t
    return out


def blocks(doc: DoclingDocument) -> list[dict]:
    out: list[dict] = []
    for item, _ in doc.iterate_items(with_groups=True):
        if _inside(item, doc) is not None:
            continue
        page = item.prov[0].page_no if getattr(item, "prov", None) else None
        base = {"ref": item.self_ref, "refs": [item.self_ref], "page": page}
        match item:
            case GroupItem(label=GroupLabel.INLINE):
                texts = [c.resolve(doc) for c in item.children]
                texts = [t for t in texts if isinstance(t, TextItem)]
                if text := _joined([t.text for t in texts]).strip():
                    page = next((t.prov[0].page_no for t in texts if t.prov), None)
                    out.append({"ref": item.self_ref, "refs": [t.self_ref for t in texts], "page": page,
                                "kind": "text", "text": text})
            case GroupItem(label=GroupLabel.SHEET):
                out.append({**base, "kind": "sheet", "text": item.name})
            case TitleItem():
                out.append({**base, "kind": "heading", "level": 1, "text": item.text})
            case SectionHeaderItem():
                out.append({**base, "kind": "heading", "level": min(6, item.level + 1), "text": item.text})
            case ListItem():
                out.append({**base, "kind": "list_item", "marker": item.marker or ("1." if item.enumerated else "•"),
                            "depth": _list_depth(item, doc), "text": item.text})
            case TableItem():
                out.append({**base, "kind": "table", "rows": _table(item)})
            case PictureItem():
                out.append({**base, "kind": "picture", "text": item.caption_text(doc)})
            case TextItem() if item.label not in (DocItemLabel.PAGE_HEADER, DocItemLabel.PAGE_FOOTER) and item.text.strip():
                out.append({**base, "kind": "text", "text": item.text})
    return out
