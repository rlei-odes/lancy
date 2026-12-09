"""Batch analysis: process a full document, jobs over many documents, saved
question sets (lancy.analysis, lancy.batch)."""

import asyncio
import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, model_validator

from lancy import analysis, auth, batch, clients, kbs
from lancy.deps import caller, readable_kb

router = APIRouter()


class AnalyzeRequest(BaseModel):
    doc: str = Field(min_length=1)
    questions: list[analysis.Question] = Field(min_length=1, max_length=analysis.MAX_QUESTIONS)


class AnalyzeResponse(BaseModel):
    doc: str
    status: Literal["ok", "too_long", "not_found"]
    answers: list[dict]   # per question: {answer, quote, quote_found}
    tokens: int           # the document's prompt in the model's tokens
    parts: int            # read in this many parts
    ms: int


@router.post("/api/v1/kbs/{kb}/analyze")
async def analyze_document(kb: str, request: AnalyzeRequest, user: auth.User = Depends(caller("batch"))) -> AnalyzeResponse:
    """Process a full document: each question answered from the document's
    whole text (in parts when it is longer than the model's context), with
    the quote that supports it; null where the document does not say."""
    await readable_kb(kb, user)
    a = await analysis.analyze(clients.llm, clients.os_client, kb, request.doc, request.questions)
    return AnalyzeResponse(doc=request.doc, status=a.status, answers=a.answers, tokens=a.tokens, parts=a.parts, ms=a.ms)


class QuestionsOrInstruction(BaseModel):
    """Typed questions, or one instruction (direct mode): exactly one of them."""
    questions: list[analysis.Question] = Field(default_factory=list, max_length=analysis.MAX_QUESTIONS)
    instruction: str | None = Field(default=None, max_length=analysis.MAX_INSTRUCTION)

    @model_validator(mode="after")
    def _one(self) -> "QuestionsOrInstruction":
        self.instruction = (self.instruction or "").strip() or None
        if bool(self.questions) == bool(self.instruction):
            raise ValueError("give either questions or an instruction")
        return self


class BatchJobRequest(QuestionsOrInstruction):
    kb: str
    title: str = Field(default="", max_length=200)
    docs: list[str] = Field(min_length=1, max_length=batch.MAX_DOCUMENTS)


@router.get("/api/v1/batch/jobs")
async def batch_jobs(user: auth.User = Depends(caller("batch"))) -> list[dict]:
    """The caller's batch jobs on KBs they may still read, newest first, with
    counts by document status."""
    jobs, readable = await asyncio.gather(asyncio.to_thread(batch.list_for, user.id),
                                          asyncio.to_thread(kbs.readable, user))
    names = {kb["name"] for kb in readable}
    return [j for j in jobs if j["kb"] in names]


@router.post("/api/v1/batch/jobs", status_code=201)
async def batch_create(request: BatchJobRequest, user: auth.User = Depends(caller("batch"))) -> dict:
    """Start a job: the questions (or, in direct mode, the instruction) put to
    each document, one after another, on the server."""
    await readable_kb(request.kb, user)
    job = await asyncio.to_thread(batch.create, user.id, request.kb, request.title.strip(), request.questions,
                                  request.docs, request.instruction)
    batch.wake()
    return job


async def _batch_job(job_id: str, user: auth.User) -> dict:
    """The caller's job, while they may still read its KB: its answers quote
    the KB's documents."""
    job = await asyncio.to_thread(batch.get, user.id, job_id)
    if job is None or not await asyncio.to_thread(kbs.can_read, user, job["kb"]):
        raise HTTPException(status_code=404, detail="no such batch job")
    return job


@router.get("/api/v1/batch/jobs/{job_id}")
async def batch_job(job_id: str, user: auth.User = Depends(caller("batch"))) -> dict:
    """A job with each document's status and answers."""
    return await _batch_job(job_id, user)


@router.post("/api/v1/batch/jobs/{job_id}/stop")
async def batch_stop(job_id: str, user: auth.User = Depends(caller("batch"))) -> dict:
    """Stop after the document under way."""
    await _batch_job(job_id, user)
    await asyncio.to_thread(batch.stop, user.id, job_id)
    return await _batch_job(job_id, user)


@router.post("/api/v1/batch/jobs/{job_id}/resume")
async def batch_resume(job_id: str, user: auth.User = Depends(caller("batch"))) -> dict:
    """Continue: the documents still missing and those that failed."""
    await _batch_job(job_id, user)
    await asyncio.to_thread(batch.resume, user.id, job_id)
    batch.wake()
    return await _batch_job(job_id, user)


@router.delete("/api/v1/batch/jobs/{job_id}", status_code=204)
async def batch_delete(job_id: str, user: auth.User = Depends(caller("batch"))) -> None:
    if not await asyncio.to_thread(batch.delete, user.id, job_id):
        raise HTTPException(status_code=404, detail="no such batch job")


@router.get("/api/v1/batch/jobs/{job_id}/export")
async def batch_export(job_id: str, format: Literal["csv", "json", "zip"] = "csv",
                       user: auth.User = Depends(caller("batch"))) -> Response:
    """The results as CSV (a row per document, answer and quote per question),
    JSON, or for a direct job a zip of one Markdown file per document."""
    job = await _batch_job(job_id, user)
    name = f"batch-{job_id[:8]}.{format}"
    headers = {"Content-Disposition": f'attachment; filename="{name}"'}
    if format == "zip":
        if job["instruction"] is None:
            raise HTTPException(status_code=422, detail="a zip export is for direct jobs")
        return Response(await asyncio.to_thread(batch.export_zip, job), media_type="application/zip", headers=headers)
    if format == "json":
        keys = ("kb", "title", "questions", "instruction", "status", "created_at", "items")
        return Response(json.dumps({k: job[k] for k in keys}, ensure_ascii=False, indent=1), media_type="application/json",
                        headers=headers)
    return PlainTextResponse(batch.export_csv(job), media_type="text/csv; charset=utf-8", headers=headers)


@router.get("/api/v1/batch/question-sets")
async def batch_question_sets(user: auth.User = Depends(caller("batch"))) -> list[dict]:
    """The caller's saved question sets (direct mode: an instruction)."""
    return await asyncio.to_thread(batch.question_sets, user.id)


@router.put("/api/v1/batch/question-sets/{name}")
async def batch_save_question_set(name: str, request: QuestionsOrInstruction,
                                  user: auth.User = Depends(caller("batch"))) -> dict:
    name = name.strip()
    if not name or len(name) > 100:
        raise HTTPException(status_code=422, detail="a question set needs a name of at most 100 characters")
    await asyncio.to_thread(batch.save_question_set, user.id, name, request.questions, request.instruction)
    return {"name": name}


@router.delete("/api/v1/batch/question-sets/{name}", status_code=204)
async def batch_delete_question_set(name: str, user: auth.User = Depends(caller("batch"))) -> None:
    if not await asyncio.to_thread(batch.delete_question_set, user.id, name):
        raise HTTPException(status_code=404, detail="no such question set")
