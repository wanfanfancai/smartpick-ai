"""Visitor-scoped chat history and versioned SSE turn commits."""

import hashlib
import json
import logging
import time
import uuid
from collections.abc import Iterator
from contextvars import copy_context
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StrictBool, field_validator
from sqlalchemy.exc import SQLAlchemyError

from backend.advisor import active_turns, preferences, workflow
from backend.advisor.advisor import MODEL, AgentState, agent, stream_advice, trace
from backend.core.access import owner
from backend.core.repository import db, query, rows, store
from backend.core.runtime import budget, operation
from backend.core.security import redact, require_safe_question, suspicious
from backend.knowledge.handoffs import enqueue, submitted
from backend.knowledge.knowledge_search import NO_ANSWER, rewrite
from backend.visits import booking

router = APIRouter(prefix="/api/shop/{store_id}/chats")


class Turn(BaseModel):
    text: str = Field(min_length=1, max_length=350)
    live: bool = False
    revision: int = Field(ge=0)

    @field_validator("text")
    @classmethod
    def clean_text(cls, text: str) -> str:
        clean = redact(text.strip())
        if not clean:
            raise ValueError("empty message")
        return clean


def visitor(request: Request) -> str:
    return hashlib.sha256(owner(request).encode()).hexdigest()


def scope(store_id: int, request: Request) -> dict:
    return dict(s=store(store_id), visitor=visitor(request))


@router.get("")
def history(store_id: int, request: Request):
    with db.connect() as conn:
        return rows(
            conn,
            "select id,title,revision from chats where s=:s and visitor=:visitor order by updated desc",
            **scope(store_id, request),
        )


@router.post("")
def create(store_id: int, request: Request):
    chat = dict(id=uuid.uuid4().hex, title="新对话", revision=0)
    with db.begin() as conn:
        query(
            conn,
            "insert into chats(id,title,revision,s,visitor,updated) values(:id,:title,:revision,:s,:visitor,:updated)",
            **chat,
            **scope(store_id, request),
            updated=time.time_ns(),
        )
    return chat


@router.get("/{chat_id}")
def read(store_id: int, chat_id: str, request: Request):
    with db.connect() as conn:
        chat = rows(
            conn,
            "select id,title,revision from chats where id=:id and s=:s and visitor=:visitor",
            id=chat_id,
            **scope(store_id, request),
        )
        if not chat:
            raise HTTPException(404, "未找到本店会话")
        turns = rows(
            conn, "select payload from chat_turns where chat_id=:id order by revision", id=chat_id
        )
        pending = workflow.load(conn, chat_id, store_id, visitor(request), chat[0]["revision"])
        return {
            "pending_task": bool(pending),
            **chat[0],
            "turns": [json.loads(row["payload"]) for row in turns],
            "handoffs": submitted(conn, store_id, chat_id),
        }


class Handoff(BaseModel):
    revision: int = Field(gt=0)
    turn_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    consent: StrictBool


@router.post("/{chat_id}/handoff")
def handoff(store_id: int, chat_id: str, request: Request, payload: Handoff):
    if not payload.consent:
        raise HTTPException(422, "请先同意将该问题发给本店")
    with db.begin() as conn:
        if not query(
            conn,
            "update chats set updated=updated where id=:id and s=:s and visitor=:visitor",
            id=chat_id,
            **scope(store_id, request),
        ).rowcount:
            raise HTTPException(404, "未找到本店会话")
        matches = rows(
            conn,
            """select t.payload from chat_turns t join chats c on c.id=t.chat_id
            where c.id=:id and c.s=:s and c.visitor=:visitor and t.revision=:revision""",
            id=chat_id,
            revision=payload.revision,
            **scope(store_id, request),
        )
        if not matches:
            raise HTTPException(404, "未找到本店对话轮次")
        turn = json.loads(matches[0]["payload"])
        if turn["id"] != payload.turn_id or not any(
            r["tool"] == "policy" and r["text"] == NO_ANSWER and not r.get("citation")
            for r in turn["results"]
        ):
            raise HTTPException(409, "只有资料不足的问题可以转交")
        enqueue(conn, store_id, chat_id, turn["id"], redact(turn["question"]))
    return {"id": turn["id"]}


@router.delete("/{chat_id}")
def delete(store_id: int, chat_id: str, request: Request):
    with db.begin() as conn:
        if not query(
            conn,
            "delete from chats where id=:id and s=:s and visitor=:visitor",
            id=chat_id,
            **scope(store_id, request),
        ).rowcount:
            raise HTTPException(404, "未找到本店会话")
        purge_chat(conn, chat_id)
    return True


def purge_chat(conn, chat_id: str) -> None:
    """Remove chat-owned records under the caller's chat lock."""
    workflow.clear(conn, chat_id)
    query(conn, "delete from knowledge_handoffs where chat_id=:id", id=chat_id)
    turns = rows(conn, "select payload from chat_turns where chat_id=:id", id=chat_id)
    for row in turns:
        key = json.loads(row["payload"])["id"]
        query(conn, "delete from consultations where id=:id", id=key)
        query(conn, "delete from calls where id=:id", id=key)
    query(conn, "delete from chat_turns where chat_id=:id", id=chat_id)


def event(kind: str, payload: object) -> str:
    return "data: " + json.dumps({"kind": kind, "data": payload}, ensure_ascii=False) + "\n\n"


def commit(chat: dict, turn: dict, store_id: int, who: str) -> bool:
    limit = budget()
    with limit.lock:
        if limit.cancelled.is_set():
            return False
        with db.begin() as conn:
            return append_turn(conn, chat, turn, store_id, who)


def append_turn(conn, chat: dict, turn: dict, store_id: int, who: str) -> bool:
    new_revision = chat["revision"] + 1
    changed = query(
        conn,
        """update chats set revision=revision+1,updated=:now,
        title=case when revision=0 then :title else title end
        where id=:id and s=:s and visitor=:visitor and revision=:revision""",
        now=time.time_ns(),
        title=turn["question"][:22],
        id=chat["id"],
        s=store_id,
        visitor=who,
        revision=chat["revision"],
    )
    if not changed.rowcount:
        return False
    if turn["mode"] == "预约服务" or chat.get("pending_task"):
        workflow.advance(conn, chat, store_id, who, turn)
    query(
        conn,
        "insert into chat_turns(chat_id,revision,payload) values(:id,:revision,:payload)",
        id=chat["id"],
        revision=new_revision,
        payload=json.dumps(turn, ensure_ascii=False),
    )
    if turn["mode"] == "预约服务":
        return True
    common = dict(id=turn["id"], s=store_id)
    query(
        conn,
        "insert into calls values(:id,:s,:mode,:ms,:tokens)",
        **common,
        mode=turn["mode"],
        ms=turn["ms"],
        tokens=turn["tokens"],
    )
    selections = [r for r in turn["results"] if r["tool"] in {"recommend", "nearby", "compare"}]
    if not selections:
        return True
    query(
        conn,
        "insert into consultations values(:id,:s,:visitor,:focus,:matched,:created)",
        **common,
        visitor=who,
        focus=turn["needs"].get("focus", "综合"),
        matched=int(any(card["product"]["stock"] for r in selections for card in r["cards"])),
        created=int(time.time()),
    )
    return True


def booking_turn(question: str, chat: dict, result: dict, started: float) -> dict:
    turns = chat["turns"]
    step = trace("预约服务", started, tool=result["tool"])
    return dict(
        id=uuid.uuid4().hex,
        question=question,
        needs=turns[-1]["needs"] if turns else {},
        overrides=preferences.overrides(turns),
        overrides_explicit=True,
        results=[result],
        mode="预约服务",
        model=None,
        trace=[step],
        advice="",
        tokens=0,
        ms=step["ms"],
    )


@router.get("/{chat_id}/confirmation/{revision}/{card}/{action}")
def confirmation_status(
    store_id: int,
    chat_id: str,
    revision: int,
    card: str,
    action: Literal["create", "cancel"],
    request: Request,
):
    with db.connect() as conn:
        records = rows(
            conn,
            """select c.revision as current_revision,t.revision,t.payload
            from chats c left join chat_turns t
            on t.chat_id=c.id and (t.revision=:r or t.revision=:next)
            where c.id=:id and c.s=:s and c.visitor=:visitor order by t.revision""",
            r=revision,
            next=revision + 1,
            id=chat_id,
            **scope(store_id, request),
        )
    if not records:
        raise HTTPException(404, "未找到本店会话")
    turns = {r["revision"]: json.loads(r["payload"]) for r in records if r["payload"]}
    turn = turns.get(revision)
    if not turn or turn["id"] != card or not turn["results"]:
        return {"state": "stale"}
    receipt = turns.get(revision + 1)
    if receipt and receipt.get("confirmed") == [card, action]:
        return {"state": "recorded", "receipt": receipt}
    expected = "confirm" if action == "create" else "cancel"
    if records[0]["current_revision"] == revision and turn["results"][0]["tool"] == expected:
        with db.connect() as conn:
            if not workflow.load(conn, chat_id, store_id, visitor(request), revision):
                return {"state": "stale"}
        return {"state": "pending"}
    return {"state": "stale"}


@router.post("/{chat_id}/resume")
@operation("booking.resume")
def resume(store_id: int, chat_id: str, request: Request, revision: int):
    started = time.monotonic()
    chat = read(store_id, chat_id, request)
    if chat["revision"] != revision:
        raise HTTPException(409, "会话已更新，请重新打开")
    if not chat["pending_task"]:
        return chat
    who = visitor(request)
    with db.begin() as conn:
        last = chat["turns"][-1]
        saved = workflow.load(conn, chat_id, store_id, who, revision)
        if not saved:
            raise HTTPException(409, "任务已变更，请重新打开")
        workflow.TurnSaver().restore(
            {"configurable": {"thread_id": saved["task"], "checkpoint_ns": ""}},
            saved["snapshot"],
            last,
        )
        changed = booking.refresh(conn, owner(request), last["results"][0])
        if changed:
            reply = booking_turn("恢复预约任务", chat, changed, started)
            if not append_turn(conn, chat, reply, store_id, who):
                raise HTTPException(409, "会话已更新，请重新打开")
    return read(store_id, chat_id, request)


@router.post("/{chat_id}/confirm")
@operation("booking.confirm")
def confirm(store_id: int, chat_id: str, request: Request, payload: booking.Confirmation):
    started = time.monotonic()
    with db.begin() as conn:
        # Lock before reading the card. Visit and receipt must commit together.
        if not query(
            conn,
            "update chats set updated=updated where id=:id and s=:s and visitor=:visitor",
            id=chat_id,
            **scope(store_id, request),
        ).rowcount:
            raise HTTPException(404, "未找到本店会话")
        records = rows(
            conn,
            "select payload from chat_turns where chat_id=:id and revision>=:r order by revision limit 2",
            id=chat_id,
            r=payload.revision,
        )
        if not records:
            raise HTTPException(409, "确认卡已失效")
        turn = json.loads(records[0]["payload"])
        if turn["id"] != payload.card:
            raise HTTPException(409, "确认卡已失效")
        if len(records) > 1:
            following = json.loads(records[1]["payload"])
            if following.get("confirmed") == [payload.card, payload.action]:
                return following
            raise HTTPException(409, "确认卡已失效，请重新打开会话")
        chat = dict(id=chat_id, revision=payload.revision, turns=[turn])
        workflow.advance(conn, chat, store_id, visitor(request), None, payload.action)
        result = booking.confirm(conn, owner(request), turn["results"][0], payload)
        reply = booking_turn(
            "确认提交" if payload.action == "create" else "确认取消", chat, result, started
        )
        reply["confirmed"] = [payload.card, payload.action]
        if not append_turn(conn, chat, reply, store_id, visitor(request)):
            raise HTTPException(409, "会话已变更")
        return reply


def process(store_id: int, who: str, chat: dict, payload: Turn, visitor_id: str) -> Iterator[str]:
    started = time.monotonic()
    turns = chat["turns"]
    with db.connect() as conn:
        history = turns
        if (
            turns
            and turns[-1]["results"]
            and workflow.stage(turns[-1]["results"][0])
            and not chat.get("pending_task")
        ):
            history = [*turns, {"results": []}]
        result = booking.plan(conn, store_id, visitor_id, history, payload.text)
    if result:
        yield event("status", "正在核对预约信息")
        turn = booking_turn(payload.text, chat, result, started)
        if commit(chat, turn, store_id, who):
            yield event("done", turn)
        else:
            yield event("error", "会话已变更，请重新打开对话")
        return
    previous = next(
        (
            [card["product"]["id"] for card in result["cards"]]
            for t in reversed(turns)
            for result in t["results"]
            if result["cards"]
        ),
        [],
    )
    context = [redact(t["question"]) for t in turns[-32:] if not suspicious(t["question"])]
    state: AgentState = {
        "store_id": store_id,
        "message": payload.text,
        "needs": preferences.effective(store_id, who, turns),
        "previous": previous,
        "context": context,
        "knowledge_question": rewrite(payload.text, context[-2:]),
        "live": payload.live,
    }
    yield event("status", "正在理解本轮需求")
    for update in agent.stream(state, stream_mode="updates", config={"recursion_limit": 5}):
        if budget().cancelled.is_set():
            return
        for node, change in update.items():
            state.update(change)
            if node == "plan":
                yield event("plan", {"tools": state["tools"], "mode": state["mode"]})
            else:
                yield event("results", state["results"])
                if state.get("fallback"):
                    yield event(
                        "status",
                        "本店缺货，正在查询同商户门店"
                        if state["fallback"] == "nearby"
                        else "其他门店暂不可用，正在核对本店库存",
                    )
    advice = ""
    generated = 0
    start = time.monotonic()
    failed = False
    try:
        for chunk in stream_advice(state):
            if isinstance(chunk, int):
                generated = chunk
            else:
                advice += chunk
                yield event("delta", chunk)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        budget().degraded = True
        budget().model_interrupted = True
        failed = True
    if generated or failed or advice:
        state["trace"].append(
            trace(
                "体验建议",
                start,
                tokens=generated,
                mode="中断，保留业务结果" if failed else "在线生成",
            )
        )
    turn = dict(
        id=uuid.uuid4().hex,
        question=payload.text,
        needs=state["needs"],
        overrides={**preferences.overrides(turns), **state["changes"]},
        overrides_explicit=True,
        results=state["results"],
        mode=state["mode"],
        model=MODEL if state["mode"] == "Qwen 工具调用" else None,
        trace=state["trace"],
        advice=advice,
        tokens=state["tokens"] + generated,
        ms=round((time.monotonic() - started) * 1000),
    )
    if commit(chat, turn, store_id, who):
        yield event("done", turn)
    else:
        yield event("error", "会话已变更，请重新打开对话")


@router.post("/{chat_id}/stop/{run_id}")
def stop(store_id: int, chat_id: str, run_id: str, request: Request):
    return active_turns.stop((store(store_id), visitor(request), chat_id, run_id))


@router.post("/{chat_id}/stream")
def stream(store_id: int, chat_id: str, request: Request, payload: Turn):
    require_safe_question(payload.text)
    chat = read(store_id, chat_id, request)
    if chat["revision"] != payload.revision:
        raise HTTPException(409, "会话已更新，请重新打开")
    who = visitor(request)

    key = (store_id, who, chat_id, request.state.request_id)
    limit = budget()

    def events():
        active_turns.start(key, limit)
        try:
            for frame in process(store_id, who, chat, payload, owner(request)):
                if limit.cancelled.is_set():
                    return
                if frame.startswith('data: {"kind": "error"'):
                    logging.getLogger("uvicorn.error").warning(
                        "request_id=%s operation=chat.stream result=revision_conflict",
                        getattr(request.state, "request_id", ""),
                    )
                yield frame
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
