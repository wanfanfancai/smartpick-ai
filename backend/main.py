import logging
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles

from backend.advisor import conversations
from backend.core.migrations import migrate
from backend.core.repository import initialize
from backend.knowledge import documents, handoffs, knowledge
from backend.store import retail, shop, workbench
from backend.visits import appointments


def create_app() -> FastAPI:
    migrate()
    initialize()
    documents.initialize()
    handoffs.initialize()
    application = FastAPI(title="SmartPick", version="0.9.0")

    @application.middleware("http")
    async def trace_request(request: Request, call_next):
        request.state.request_id = uuid.uuid4().hex
        start = time.monotonic()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Request-ID"] = request.state.request_id
            if request.url.path.startswith("/api/"):
                response.headers.setdefault("Cache-Control", "no-store")
            return response
        finally:
            if request.url.path.startswith("/api/"):
                route = getattr(request.scope.get("route"), "path", "unmatched")
                logging.getLogger("uvicorn.error").info(
                    "request_id=%s operation=%s %s status=%s headers_ms=%s",
                    request.state.request_id,
                    request.method,
                    route,
                    status,
                    round((time.monotonic() - start) * 1000),
                )

    for module in (shop, appointments, workbench, retail, conversations, knowledge, handoffs):
        application.include_router(module.router)
    dist = Path(__file__).resolve().parents[1] / "frontend" / "dist"
    if dist.is_dir():
        application.mount("/", StaticFiles(directory=dist, html=True))
    return application


app = create_app()
