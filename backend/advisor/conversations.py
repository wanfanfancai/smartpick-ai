import hashlib
import json
import logging
from contextvars import copy_context
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.exc import SQLAlchemyError

from backend.advisor import active_turns, chat_service
from backend.advisor import chat_repository as chats
from backend.advisor.turns import Turn, process
from backend.core.access import owner
from backend.core.repository import store
from backend.core.runtime import budget
from backend.core.security import require_safe_question
from backend.visits import booking

router = APIRouter(prefix="/api/shop/{store_id}/chats")


async def not_found(request: Request, exc: chats.ChatNotFound) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=404)


def visitor(request: Request) -> str:
    return hashlib.sha256(owner(request).encode()).hexdigest()


def event(kind: str, payload: object) -> str:
    return "data: " + json.dumps({"kind": kind, "data": payload}, ensure_ascii=False) + "\n\n"


@router.get("")
def history(store_id: int, request: Request):
    return chats.history(store_id, visitor(request))


@router.post("")
def create(store_id: int, request: Request):
    return chats.create(store_id, visitor(request))


@router.get("/{chat_id}")
def read(store_id: int, chat_id: str, request: Request):
    return chats.read(store_id, chat_id, visitor(request))


@router.post("/{chat_id}/handoff")
def handoff(store_id: int, chat_id: str, request: Request, payload: chat_service.Handoff):
    return chat_service.handoff(store_id, chat_id, visitor(request), payload)


@router.delete("/{chat_id}")
def delete(store_id: int, chat_id: str, request: Request):
    return chats.delete(store_id, chat_id, visitor(request))


@router.get("/{chat_id}/confirmation/{revision}/{card}/{action}")
def confirmation_status(
    store_id: int,
    chat_id: str,
    revision: int,
    card: str,
    action: Literal["create", "cancel"],
    request: Request,
):
    return chat_service.confirmation_status(
        store_id, chat_id, revision, card, action, visitor(request)
    )


@router.post("/{chat_id}/resume")
def resume(store_id: int, chat_id: str, request: Request, revision: int):
    return chat_service.resume(store_id, chat_id, visitor(request), owner(request), revision)


@router.post("/{chat_id}/confirm")
def confirm(store_id: int, chat_id: str, request: Request, payload: booking.Confirmation):
    return chat_service.confirm(store_id, chat_id, visitor(request), owner(request), payload)


@router.post("/{chat_id}/stop/{run_id}")
def stop(store_id: int, chat_id: str, run_id: str, request: Request):
    return active_turns.stop((store(store_id), visitor(request), chat_id, run_id))


@router.post("/{chat_id}/stream")
def stream(store_id: int, chat_id: str, request: Request, payload: Turn):
    require_safe_question(payload.text)
    who = visitor(request)
    chat = chats.read(store_id, chat_id, who)
    if chat["revision"] != payload.revision:
        raise HTTPException(409, "会话已更新，请重新打开")

    key = (store_id, who, chat_id, request.state.request_id)
    limit = budget()

    def events():
        active_turns.start(key, limit)
        try:
            for kind, data in process(store_id, who, chat, payload, owner(request)):
                if limit.cancelled.is_set():
                    return
                if kind == "error":
                    logging.getLogger("uvicorn.error").warning(
                        "request_id=%s operation=chat.stream result=revision_conflict",
                        getattr(request.state, "request_id", ""),
                    )
                yield event(kind, data)
        except HTTPException as exc:
            yield event("error", exc.detail)
        except SQLAlchemyError as exc:
            logging.getLogger("uvicorn.error").warning(
                "request_id=%s operation=chat.stream result=%s",
                getattr(request.state, "request_id", ""),
                type(exc).__name__,
            )
            yield event("error", "数据暂不可用，刷新后请重试")

        finally:
            active_turns.finish(key)

    def contextual_events():
        # Starlette may resume the sync iterator in a fresh worker context per frame.
        ctx = copy_context()
        source = events()
        try:
            while (frame := ctx.run(next, source, None)) is not None:
                yield frame
        finally:
            ctx.run(source.close)

    return StreamingResponse(
        contextual_events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
