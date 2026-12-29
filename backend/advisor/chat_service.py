import json
import time
import uuid
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field, StrictBool

from backend.advisor import chat_repository as chats
from backend.advisor import preferences, workflow
from backend.advisor.agent_state import trace
from backend.core.repository import db
from backend.core.runtime import operation
from backend.core.security import redact
from backend.knowledge.handoffs import enqueue
from backend.knowledge.knowledge_search import NO_ANSWER
from backend.visits import booking


class Handoff(BaseModel):
    revision: int = Field(gt=0)
    turn_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    consent: StrictBool


def handoff(store_id: int, chat_id: str, who: str, payload: Handoff):
    if not payload.consent:
        raise HTTPException(422, "请先同意将该问题发给本店")
    with db.begin() as conn:
        chats.lock_chat(conn, store_id, who, chat_id)
        turn = chats.handoff_turn(conn, store_id, who, chat_id, payload.revision)
        if turn["id"] != payload.turn_id or not any(
            r["tool"] == "policy" and r["text"] == NO_ANSWER and not r.get("citation")
            for r in turn["results"]
        ):
            raise HTTPException(409, "只有资料不足的问题可以转交")
        enqueue(conn, store_id, chat_id, turn["id"], redact(turn["question"]))
    return {"id": turn["id"]}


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


def confirmation_status(
    store_id: int,
    chat_id: str,
    revision: int,
    card: str,
    action: Literal["create", "cancel"],
    who: str,
):
    records = chats.receipt_records(store_id, who, chat_id, revision)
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
            if not workflow.load(conn, chat_id, store_id, who, revision):
                return {"state": "stale"}
        return {"state": "pending"}
    return {"state": "stale"}


@operation("booking.resume")
def resume(store_id: int, chat_id: str, who: str, visitor_id: str, revision: int):
    started = time.monotonic()
    chat = chats.read(store_id, chat_id, who)
    if chat["revision"] != revision:
        raise HTTPException(409, "会话已更新，请重新打开")
    if not chat["pending_task"]:
        return chat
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
        changed = booking.refresh(conn, visitor_id, last["results"][0])
        if changed:
            reply = booking_turn("恢复预约任务", chat, changed, started)
            if not chats.append_turn(conn, chat, reply, store_id, who):
                raise HTTPException(409, "会话已更新，请重新打开")
    return chats.read(store_id, chat_id, who)


@operation("booking.confirm")
def confirm(store_id: int, chat_id: str, who: str, visitor_id: str, payload: booking.Confirmation):
    started = time.monotonic()
    with db.begin() as conn:
        # Lock before reading the card. Visit and receipt must commit together.
        chats.lock_chat(conn, store_id, who, chat_id)
        records = chats.confirmation_turns(conn, chat_id, payload.revision)
        if not records:
            raise HTTPException(409, "确认卡已失效")
        turn = records[0]
        if turn["id"] != payload.card:
            raise HTTPException(409, "确认卡已失效")
        if len(records) > 1:
            following = records[1]
            if following.get("confirmed") == [payload.card, payload.action]:
                return following
            raise HTTPException(409, "确认卡已失效，请重新打开会话")
        chat = dict(id=chat_id, revision=payload.revision, turns=[turn])
        workflow.advance(conn, chat, store_id, who, None, payload.action)
        result = booking.confirm(conn, visitor_id, turn["results"][0], payload)
        reply = booking_turn(
            "确认提交" if payload.action == "create" else "确认取消", chat, result, started
        )
        reply["confirmed"] = [payload.card, payload.action]
        if not chats.append_turn(conn, chat, reply, store_id, who):
            raise HTTPException(409, "会话已变更")
        return reply
