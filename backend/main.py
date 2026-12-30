from pathlib import Path

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles

from backend.advisor import chat_repository, conversations, preferences, workflow
from backend.core.migrations import migrate
from backend.core.partner import validate_bindings
from backend.core.repository import initialize
from backend.core.security import invalid_request
from backend.core.traffic import Traffic
from backend.knowledge import documents, evaluation, handoffs, knowledge
from backend.store import offers, retail, shop, workbench
from backend.visits import appointments


def create_app() -> FastAPI:
    validate_bindings()
    migrate()
    initialize()
    workflow.cleanup()
    documents.initialize()
    handoffs.initialize()
    application = FastAPI(title="SmartPick", version="0.17.0")

    application.add_exception_handler(RequestValidationError, invalid_request)
    application.add_exception_handler(chat_repository.ChatNotFound, conversations.not_found)
    application.add_middleware(Traffic)
    for module in (
        shop,
        offers,
        appointments,
        workbench,
        retail,
        preferences,
        conversations,
        knowledge,
        evaluation,
        handoffs,
    ):
        application.include_router(module.router)
    dist = Path(__file__).resolve().parents[1] / "frontend" / "dist"
    if dist.is_dir():
        application.mount("/", StaticFiles(directory=dist, html=True))
    return application


app = create_app()
