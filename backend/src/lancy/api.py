"""HTTP API: the app, its lifespan and its routes (lancy.routes, by area).

    uvicorn lancy.api:app --reload
"""

import asyncio
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from lancy import (
    answer,
    batch,
    clients,
    db,
    entity_queue,
    entity_summary,
    llm_settings,
    originals,
    ranking,
    retention,
    search,
)
from lancy.deps import SESSION_COOKIE  # noqa: F401  (the session cookie's name, also for tests)
from lancy.embedding import query_embedder
from lancy.routes import admin, auth, chat, directory, entities, intake, viewer
from lancy.routes import batch as batch_routes
from lancy.routes import search as search_routes


@asynccontextmanager
async def lifespan(app: FastAPI):
    # A document source file that cannot be used stops the start, not a reader's first view.
    await asyncio.to_thread(originals.check_sources)
    clients.os_client = search.client()
    clients.embedder = query_embedder()
    clients.ranker = ranking.ranker()
    clients.http = httpx.AsyncClient(timeout=60)
    await db.init()
    await asyncio.to_thread(llm_settings.load)  # the administration's LLM over the deployment's
    clients.llm = answer.generator()
    await search.ensure_mapping(clients.os_client)
    await search.ensure_entities_index(clients.os_client)
    await search.ensure_search_pipelines(clients.os_client)
    retention_loop = asyncio.create_task(retention.loop())
    batch_loop = asyncio.create_task(batch.loop(clients.os_client))
    originals_loop = asyncio.create_task(originals.loop())
    entity_queue.register_summarizer(entity_summary.handle_job)
    entity_queue_loop = asyncio.create_task(entity_queue.loop(clients.os_client))
    try:
        yield
    finally:
        # Background work ends before the clients it uses close: the runners,
        # and answers still being written for a client that went away.
        tasks = [retention_loop, batch_loop, originals_loop, entity_queue_loop, *chat.running_answers()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await clients.ranker.aclose()
        await clients.http.aclose()
        await clients.os_client.close()


# FastAPI's own OpenTelemetry instrumentation off: no spans, metrics or
# exception logs collected, and no exporter configured from the environment.
app = FastAPI(title="Lancy", lifespan=lifespan, telemetry={
    "tracing": False, "metrics": False, "logs": False, "operation_spans": False, "auto_configure": False})

for routes in (auth, search_routes, viewer, chat, batch_routes, intake, entities, admin, directory):
    app.include_router(routes.router)


@app.get("/healthz", include_in_schema=False)
async def healthz() -> dict:
    """Liveness for container healthchecks and proxies: the process serves
    requests. No login, and nothing about the services behind it."""
    return {"status": "ok"}
