from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from backend.advisor import conversations
from backend.core.repository import initialize
from backend.knowledge import documents, knowledge
from backend.store import retail, shop, workbench
from backend.visits import appointments


def create_app() -> FastAPI:
    initialize()
    documents.initialize()
    application = FastAPI(title="SmartPick", version="0.6.0")
    for module in (shop, appointments, workbench, retail, conversations, knowledge):
        application.include_router(module.router)
    dist = Path(__file__).resolve().parents[1] / "frontend" / "dist"
    if dist.is_dir():
        application.mount("/", StaticFiles(directory=dist, html=True))
    return application


app = create_app()
