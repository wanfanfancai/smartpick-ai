"""Visit invariants shared by HTTP forms and chat. Caller owns the transaction."""

import hashlib
import time
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from backend.core.repository import products, query, rows, slots, store
from backend.core.schemas import Booking


def create_visit(connection, store_id: int, payload: Booking, visitor_id: str) -> str:
    if not payload.consent or not payload.nick.strip():
        raise HTTPException(400, "需要昵称和授权")
    id = hashlib.sha256(f"{visitor_id}-{store_id}-{payload.key}".encode()).hexdigest()[:20]
    # Serialize capacity checks for this small demo store.
    query(connection, "update offers set v=v where s=:s and i=0", s=store(store_id))
    if payload.i:
        query(connection, "update offers set v=v where s=:s and i=:i", s=store_id, i=payload.i)
    existing = rows(connection, "select * from visits where id=:id", id=id)
    if existing:
        if any(existing[0][k] != getattr(payload, k) for k in ("i", "slot", "nick", "summary")):
            raise HTTPException(409, "重复请求内容发生变化")
        return id
    item = products(connection, store_id)[payload.i]
    if not item["stock"] or item["v"] != payload.v:
        raise HTTPException(409, "库存或报价有变化，请重新选择商品")
    if payload.slot not in slots(connection, store_id):
        raise HTTPException(409, "该时段已满或过期，请重新预约")
    query(
        connection,
        "insert into visits values(:id,:s,:i,:who,:slot,'待确认',:price,:nick,:summary,:created)",
        id=id,
        s=store_id,
        i=payload.i,
        who=visitor_id,
        slot=payload.slot,
        price=item["price"],
        nick=payload.nick,
        summary=payload.summary,
        created=int(time.time()),
    )
    return id


def transition(connection, visit: dict, status: str) -> None:
    if status == visit["status"] == "已取消":
        return
    targets = {
        "待确认": ["已确认", "已取消"],
        "已确认": ["已到店", "未到店", "已取消"],
        "已到店": ["已完成"],
    }
    if status not in targets.get(visit["status"], []):
        raise HTTPException(409, "当前状态无法操作")
    if status == "未到店" and visit["slot"] > datetime.now(timezone(timedelta(hours=8))).strftime(
        "%Y-%m-%d %H:%M"
    ):
        raise HTTPException(409, "预约时间还没到")
    if not query(
        connection,
        "update visits set status=:n where id=:id and status=:old",
        id=visit["id"],
        n=status,
        old=visit["status"],
    ).rowcount:
        raise HTTPException(409, "预约已更新")
