"""Durable LangGraph interrupts at the same commit boundary as chat turns.

Each transition has an isolated saver. Persist only the latest suspended tuple
using the caller's transaction, never a second connection or a pickle payload.
"""

import json
import time
import uuid
from typing import Literal, TypedDict

from fastapi import HTTPException
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Interrupt, interrupt

from backend.core.repository import db, query
from backend.core.runtime import operation

VERSION = 1
TTL = 24 * 3600
MAX_STEPS = 24


class Progress(TypedDict):
    stage: str
    card: str
    steps: int
    stalls: int


def wait_for_user(state: Progress) -> Command[Literal["wait_for_user", "__end__"]]:
    decision = interrupt({"stage": state["stage"], "card": state["card"]})
    if decision["previous"] != state["card"]:
        raise HTTPException(409, "任务版本已变更")
    action = decision["action"]
    if action in ("create", "cancel"):
        expected = "confirm" if action == "create" else "cancel"
        if state["stage"] != expected:
            raise HTTPException(409, "确认操作不匹配")
    if not decision["stage"]:
        return Command(update={"stage": "finished"}, goto=END)
    return Command(
        update={
            "stage": decision["stage"],
            "card": decision["card"],
            "steps": state["steps"] + 1,
            "stalls": decision["stalls"],
        },
        goto="wait_for_user",
    )


builder = StateGraph(Progress)
builder.add_node("wait_for_user", wait_for_user)
builder.add_edge(START, "wait_for_user")


def stage(result: dict) -> str:
    if result.get("selecting"):
        return "choose_visit"
    if result.get("tool") in ("confirm", "cancel"):
        return result["tool"]
    if result.get("alternatives"):
        return "choose_offer"
    if draft := result.get("draft"):
        return "choose_time" if "i" in draft else "choose_model"
    return ""


def load(conn, chat_id: str, s: int, visitor: str, revision: int):
    return (
        query(
            conn,
            """select task,snapshot from booking_checkpoints
        where chat_id=:id and s=:s and visitor=:visitor and revision=:revision
        and schema_version=:version and expires>:now""",
            id=chat_id,
            s=s,
            visitor=visitor,
            revision=revision,
            version=VERSION,
            now=int(time.time()),
        )
        .mappings()
        .first()
    )


def cleanup():
    with db.begin() as conn:
        query(
            conn,
            "delete from booking_checkpoints where expires<=:now or schema_version<:version",
            now=int(time.time()),
            version=VERSION,
        )


def clear(conn, chat_id: str):
    query(conn, "delete from booking_checkpoints where chat_id=:id", id=chat_id)


class TurnSaver(InMemorySaver):
    """One graph, no subgraphs. Only a single pending interrupt is serializable."""

    def restore(self, config: dict, raw: str, previous: dict) -> Progress:
        try:
            data = json.loads(raw)
            cp = data["checkpoint"]
            state = cp["channel_values"]
            if (
                cp["v"] != 4
                or not isinstance(state.get("stalls"), int)
                or not isinstance(state.get("steps"), int)
                or state["card"] != previous["id"]
                or state["stage"] != stage(previous["results"][0])
                or "branch:to:wait_for_user" not in state
            ):
                raise ValueError
            saved = self.put(config, cp, data["metadata"], cp["channel_versions"])
            pause = Interrupt(
                value={"stage": state["stage"], "card": state["card"]}, id=data["interrupt"]
            )
            self.put_writes(saved, [("__interrupt__", [pause])], data["node"])
            return state
        except (KeyError, ValueError, TypeError, IndexError) as exc:
            raise HTTPException(409, "任务版本不可恢复，请放弃草稿后重新预约") from exc

    def snapshot(self, config: dict) -> str:
        item = self.get_tuple(config)
        ((node, key, pauses),) = item.pending_writes
        if key != "__interrupt__" or len(pauses) != 1:
            raise RuntimeError("Expected a single booking interrupt")
        return json.dumps(
            dict(
                checkpoint=item.checkpoint,
                metadata=item.metadata,
                node=node,
                interrupt=pauses[0].id,
            )
        )


@operation("booking.transition")
def advance(conn, chat: dict, s: int, visitor: str, turn: dict | None, action: str = "edit"):
    """Called under the owning chat's revision lock; never perform visit writes here."""
    previous = chat["turns"][-1] if chat["turns"] else None
    current = load(conn, chat["id"], s, visitor, chat["revision"]) if previous else None
    next_stage = stage(turn["results"][0]) if turn and turn["results"] else ""
    if not current and chat.get("pending_task") and next_stage:
        raise HTTPException(409, "预约任务已过期，请重新打开会话")
    if action in ("create", "cancel") and not current:
        raise HTTPException(409, "确认卡已过期，请重新预约或查询")
    if not current and not next_stage:
        if previous and previous["results"] and stage(previous["results"][0]):
            clear(conn, chat["id"])
        return
    task = current["task"] if current else uuid.uuid4().hex
    config = {"configurable": {"thread_id": task, "checkpoint_ns": ""}, "recursion_limit": 4}
    saver = TurnSaver()
    graph = builder.compile(checkpointer=saver)
    if current:
        try:
            state = saver.restore(config, current["snapshot"], previous)
        except HTTPException:
            if turn and turn["results"][0].get("tool") == "discard":
                clear(conn, chat["id"])
                return
            raise
        if next_stage and state["steps"] >= MAX_STEPS:
            raise HTTPException(409, "预约步骤已达上限，请放弃草稿后重新开始")
        repeated = turn and turn["results"] == previous["results"]
        stalls = state["stalls"] + 1 if repeated else 0
        if next_stage and stalls >= 3:
            raise HTTPException(409, "预约条件未变化，请修改机型、门店或时间，或放弃预约")
        command = Command(
            resume=dict(
                previous=previous["id"],
                action=action,
                stalls=stalls,
                stage=next_stage,
                card=turn["id"] if turn else "",
            )
        )
    else:
        command = Progress(stage=next_stage, steps=1, stalls=0, card=turn["id"])
    output = graph.invoke(command, config, durability="sync")
    clear(conn, chat["id"])
    if next_stage:
        if not output.get("__interrupt__"):
            raise RuntimeError("Booking must pause before commit")
        query(
            conn,
            """insert into booking_checkpoints
            (chat_id,s,visitor,revision,task,schema_version,expires,snapshot)
            values(:id,:s,:visitor,:revision,:task,:version,:expires,:snapshot)""",
            id=chat["id"],
            s=s,
            visitor=visitor,
            revision=chat["revision"] + 1,
            task=task,
            version=VERSION,
            expires=int(time.time()) + TTL,
            snapshot=saver.snapshot(config),
        )
    elif output["stage"] != "finished":
        raise HTTPException(409, "任务尚未结束")
