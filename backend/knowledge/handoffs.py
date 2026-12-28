"""Store-scoped requests for questions the published knowledge base could not answer."""

import json
import time
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, StrictBool

from backend.core.access import audit, staff
from backend.core.repository import db, query, rows
from backend.knowledge.knowledge import answer

router = APIRouter(prefix="/api/staff/{store_id}/handoffs")


def initialize() -> None:
    with db.begin() as conn:
        query(
            conn,
            """create table if not exists knowledge_handoffs(
            id text primary key, s int not null, chat_id text not null,
            question text not null, created bigint not null,
            reason text, note text, review text,
            revision int not null default 0, checked text, checked_at bigint)""",
        )
        query(
            conn,
            """create index if not exists knowledge_handoffs_store
            on knowledge_handoffs(s,created desc)""",
        )
        query(
            conn,
            "create index if not exists knowledge_handoffs_chat on knowledge_handoffs(s,chat_id)",
        )


def enqueue(store_id: int, chat_id: str, turn_id: str, question: str) -> None:
    with db.begin() as conn:
        query(
            conn,
            """insert into knowledge_handoffs(id,s,chat_id,question,created)
            values(:id,:s,:chat,:q,:t) on conflict(id) do nothing""",
            id=turn_id,
            s=store_id,
            chat=chat_id,
            q=question,
            t=int(time.time()),
        )


def submitted(conn, store_id: int, chat_id: str) -> list[str]:
    return [
        item["id"]
        for item in rows(
            conn,
            "select id from knowledge_handoffs where s=:s and chat_id=:chat",
            s=store_id,
            chat=chat_id,
        )
    ]


def record(conn, store_id: int, key: str) -> dict:
    items = rows(conn, "select * from knowledge_handoffs where id=:id and s=:s", id=key, s=store_id)
    if not items:
        raise HTTPException(404, "未找到本店转交记录")
    return items[0]


class Revision(BaseModel):
    revision: int = Field(ge=0)


class Classification(Revision):
    reason: Literal["missing", "outdated", "manual"]
    note: str = Field(default="", max_length=350)


class Review(Revision):
    relevant: StrictBool


def update(conn, sql: str, **params) -> None:
    if not query(conn, sql, **params).rowcount:
        raise HTTPException(409, "记录已变更，请刷新后再操作")


@router.get("")
def listing(store_id: int, request: Request):
    staff(request, store_id, "handoffs")
    with db.connect() as conn:
        items = rows(
            conn,
            """select * from knowledge_handoffs where s=:s
            order by created desc,id limit 100""",
            s=store_id,
        )
    for item in items:
        item["checked"] = json.loads(item["checked"]) if item["checked"] else None
    return items


@router.patch("/{key}")
def classify(store_id: int, key: str, request: Request, payload: Classification):
    actor = staff(request, store_id, "handoffs")
    with db.begin() as conn:
        record(conn, store_id, key)
        update(
            conn,
            """update knowledge_handoffs set reason=:reason,note=:note,
            checked=null,checked_at=null,review=null,revision=revision+1
            where s=:s and id=:id and revision=:v""",
            s=store_id,
            id=key,
            v=payload.revision,
            reason=payload.reason,
            note=payload.note.strip(),
        )
        audit(conn, request, actor, store_id, "handoff.classify", key)
    return True


@router.post("/{key}/retest")
def retest(store_id: int, key: str, request: Request, payload: Revision):
    actor = staff(request, store_id, "handoffs")
    with db.connect() as conn:
        item = record(conn, store_id, key)
    if item["revision"] != payload.revision:
        raise HTTPException(409, "记录已变更，请刷新后再操作")
    if not item["reason"]:
        raise HTTPException(409, "请先标记问题原因")
    result = answer(store_id, item["question"])
    snapshot = {k: result[k] for k in ("answer", "source", "citation")}
    with db.begin() as conn:
        update(
            conn,
            """update knowledge_handoffs set checked=:checked,checked_at=:now,
            review=null,revision=revision+1 where s=:s and id=:id and revision=:v""",
            checked=json.dumps(snapshot, ensure_ascii=False),
            now=int(time.time()),
            s=store_id,
            id=key,
            v=item["revision"],
        )
        audit(conn, request, actor, store_id, "handoff.retest", key)
    return True


@router.post("/{key}/review")
def review(store_id: int, key: str, request: Request, payload: Review):
    actor = staff(request, store_id, "handoffs")
    with db.begin() as conn:
        item = record(conn, store_id, key)
        checked = json.loads(item["checked"]) if item["checked"] else None
        if not checked or not checked["citation"]:
            raise HTTPException(409, "请先复测并取得引用")
        update(
            conn,
            """update knowledge_handoffs set review=:review,revision=revision+1
            where s=:s and id=:id and revision=:v""",
            s=store_id,
            id=key,
            v=payload.revision,
            review="accepted" if payload.relevant else "rejected",
        )
        audit(conn, request, actor, store_id, "handoff.review", key)
    return True
