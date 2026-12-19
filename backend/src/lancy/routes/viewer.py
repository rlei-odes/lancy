"""The citation viewer: a document's original, where its chunks sit on the
pages, and the document as Docling parsed it."""

import asyncio
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from lancy import auth, clients, events, intake, originals, parsing, search, structure
from lancy.config import settings
from lancy.deps import caller, readable_kb

router = APIRouter()


class DocumentPositions(BaseModel):
    doc: str
    filename: str
    original: bool        # the original file can be had (`/file`): kept, cached, or from the KB's document source
    chunks: list[dict]    # {id, part, chunk_index, page_start, page_end, boxes: [{page, box: [l, t, r, b]}]}


@router.get("/api/v1/kbs/{kb}/positions")
async def kb_positions(kb: str, doc: str, user: auth.User = Depends(caller("chunks:read"))) -> DocumentPositions:
    """For the citation viewer: where each chunk of a document sits on its
    pages (boxes as fractions of the page, origin top left), and whether the
    original can be fetched."""
    await readable_kb(kb, user)
    chunks = await search.positions(clients.os_client, settings().index, kb, doc)
    if not chunks:
        raise HTTPException(status_code=404, detail="no such document in this KB")
    located = await asyncio.to_thread(intake.locate, kb, doc)
    return DocumentPositions(doc=doc, filename=Path(doc).name, chunks=chunks, original=located.available)


class ParsedPart(BaseModel):
    attachment: str | None     # None: the file itself; else an email attachment's name
    blocks: list[dict]         # lancy.structure.blocks


def _parsed(kb: str, doc: str) -> list[ParsedPart] | None:
    """From the parse cache: a pushed version's by its hash (the file need
    not be there), a corpus document's by its file."""
    located = intake.locate(kb, doc)
    if located.version is not None:
        result = parsing.cached(located.path or Path(doc), located.version["content_hash"])
    else:
        result = parsing.cached(located.path) if located.path else None
    if result is None:
        return None
    parsing.clean(result)  # as the chunks were cleaned
    return [ParsedPart(attachment=p.attachment, blocks=structure.blocks(p.doc)) for p in result.parts]


@router.get("/api/v1/kbs/{kb}/parsed")
async def kb_parsed(kb: str, doc: str, user: auth.User = Depends(caller("chunks:read"))) -> list[ParsedPart]:
    """A document as Docling parsed it, in reading order, per part (the file,
    then an email's attachments): what the citation viewer shows for formats
    without pages. From the parse cache only; never parses."""
    await readable_kb(kb, user)
    if not await search.has_document(clients.os_client, settings().index, kb, doc):
        raise HTTPException(status_code=404, detail="no such document in this KB")
    parts = await asyncio.to_thread(_parsed, kb, doc)
    if parts is None:
        raise HTTPException(status_code=404, detail="the parsed document is not available")
    return parts


# What a fetch that failed answers: the original not kept, its file in the
# DMS changed since it was indexed, the DMS refused or did not answer.
_STATUS = {"no_source": 404, "not_found": 404, "changed": 409, "refused": 502, "unreachable": 504, "too_large": 502}


@router.get("/api/v1/kbs/{kb}/file")
async def kb_file(kb: str, doc: str, download: bool = False,
                  user: auth.User = Depends(caller("documents:read"))) -> FileResponse:
    """The original file of a document in the index (also a superseded or
    invalid version), shown in the browser or, with `download`, saved.
    Only a PDF is shown inline: any other file is served on the app's own
    origin, where an HTML or SVG file would run its scripts, so it is always
    a download, sandboxed should a browser render it anyway.

    In a KB with a document source, an original not kept or cached is
    fetched from the DMS first, and served only when it is byte for byte the
    file that was indexed."""
    await readable_kb(kb, user)
    if not await search.has_document(clients.os_client, settings().index, kb, doc):
        raise HTTPException(status_code=404, detail="no such document in this KB")
    try:
        path = await asyncio.to_thread(intake.open_original, kb, doc)
    except originals.OriginalUnavailable as exc:
        if exc.kind != "no_source":
            # The DMS's file changed, or the DMS refused or failed: for the admin's event log.
            await asyncio.to_thread(events.record, "original", exc.kind, user_id=user.id,
                                    username=user.username, kb=kb, subject=doc, detail={"error": str(exc)})
        raise HTTPException(status_code=_STATUS[exc.kind], detail=str(exc)) from exc
    inline = not download and path.suffix.lower() == ".pdf"
    headers = {"X-Content-Type-Options": "nosniff"}
    if not inline:
        headers["Content-Security-Policy"] = "sandbox"
    return FileResponse(path, filename=Path(doc).name, headers=headers,
                        content_disposition_type="inline" if inline else "attachment")
