import hashlib
import os
import time
import uuid

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from backend.advisor.guide import evaluate
from backend.core.access import audit, login_demo, login_employee, revoke, staff
from backend.core.model_client import MODEL_KEY, _complete
from backend.core.repository import db, query, rows, store
from backend.core.schemas import Offer
from backend.core.security import safe_model_text, security_event

router = APIRouter()


class StaffLogin(BaseModel):
    username: str = Field(default="", max_length=64)
    password: str = Field(default="", max_length=128)
    code: str = Field(default="", max_length=64)


@router.post("/api/staff/{store_id}/login")
def login(store_id: int, payload: StaffLogin, response: Response):
    store(store_id)
    response.headers["Cache-Control"] = "no-store"
    result = (
        login_employee(payload.username.strip().lower(), payload.password, store_id, response)
        if payload.username
        else login_demo(payload.code, store_id, response)
    )
    security_event("staff_login_success")
    return result


@router.get("/api/staff/{store_id}/session")
def session(store_id: int, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return staff(request, store_id, None).public()


@router.post("/api/logout")
def logout(request: Request, response: Response):
    revoke(request, response)
    return True


@router.get("/api/staff/{store_id}/audit")
def audit_log(store_id: int, request: Request, response: Response):
    staff(request, store_id, "audit")
    response.headers["Cache-Control"] = "no-store"
    with db.connect() as conn:
        return rows(
            conn,
            """select created,username,role,action,target,request_id
            from staff_audit where store=:s order by created desc,id limit 100""",
            s=store_id,
        )


@router.get("/api/staff/{store_id}")
def desk(store_id: int, request: Request):
    staff(request, store_id)
    with db.connect() as connection:
        # Cohort: unique browsers that asked for recommendations in this store.
        consultations = rows(
            connection,
            "select visitor,min(created) as first_seen,max(matched) as matched from consultations where s=:s group by visitor",
            s=store_id,
        )
        first_seen = {row["visitor"]: row["first_seen"] for row in consultations}
        booked = set()
        arrived = set()
        for visit in rows(
            connection,
            "select owner,status,created from visits where s=:s and status!='已取消'",
            s=store_id,
        ):
            visitor = hashlib.sha256(visit["owner"].encode()).hexdigest()
            if visitor in first_seen and visit["created"] >= first_seen[visitor]:
                booked.add(visitor)
                if visit["status"] in ("已到店", "已完成"):
                    arrived.add(visitor)
        return dict(
            insights=dict(
                visitors=len(consultations),
                matched=sum(x["matched"] for x in consultations),
                booked=len(booked),
                arrived=len(arrived),
                preferences=rows(
                    connection,
                    "select focus,count(*) as n from consultations where s=:s group by focus order by n desc",
                    s=store_id,
                ),
                modes=rows(
                    connection,
                    "select mode,count(*) as n from calls where s=:s group by mode order by n desc",
                    s=store_id,
                ),
            ),
            visits=rows(
                connection,
                "select id,s,i,slot,status,price,nick,summary from visits where s=:s order by created desc",
                s=store_id,
            ),
            stats=rows(
                connection,
                "select count(*) as n,avg(ms) as latency,sum(tokens) as tokens from calls where s=:s",
                s=store_id,
            )[0],
        )


@router.get("/api/staff/{store_id}/pilot")
def pilot(store_id: int, request: Request):
    staff(request, store_id)
    with db.connect() as conn:
        queue = rows(
            conn,
            """select count(*) as total,
            count(case when h.reason is null then 1 end) as pending,
            min(case when h.reason is null then h.created end) as oldest_pending,
            count(case when h.checked is not null then 1 end) as retested,
            count(case when h.review='accepted' then 1 end) as reviewed_passed,
            avg(case when a.first_ms is not null then a.first_ms / 1000.0 - h.created end) as first_response_seconds
            from knowledge_handoffs h left join (
                select target,min(created) as first_ms from staff_audit
                where store=:s and action='handoff.classify' group by target
            ) a on a.target=h.id where h.s=:s""",
            s=store_id,
        )[0]
        calls = rows(
            conn,
            """select
            count(case when mode='Qwen 工具调用' or mode like '%模型异常%' then 1 end) as attempted,
            count(case when mode like '%模型异常%' then 1 end) as fallback
            from calls where s=:s""",
            s=store_id,
        )[0]
    now = int(time.time())
    oldest = queue.pop("oldest_pending")
    return dict(
        queue=queue,
        calls=calls,
        oldest_pending_seconds=max(0, now - oldest) if oldest is not None else None,
    )


@router.put("/api/staff/{store_id}/offer/{i}")
def edit(store_id: int, i: int, payload: Offer, request: Request):
    actor = staff(request, store_id, "offers")
    if payload.discount >= payload.base:
        raise HTTPException(400, "优惠必须低于原价")
    with db.begin() as connection:
        if not query(
            connection,
            "update offers set base=:base,discount=:discount,stock=:stock,v=v+1 where i=:i and s=:s and v=:v",
            s=store_id,
            i=i,
            **payload.model_dump(),
        ).rowcount:
            raise HTTPException(409, "数据已变化，请刷新")
        audit(connection, request, actor, store_id, "offer.update", str(i))
    return True


@router.post("/api/staff/{store_id}/eval")
def run(store_id: int, request: Request, live: bool = False):
    staff(request, store_id)
    if live and not MODEL_KEY:
        raise HTTPException(400, "未配置模型")
    return evaluate(live)


@router.post("/api/staff/{store_id}/draft/{visit_id}")
def draft(store_id: int, visit_id: str, request: Request):
    """Only share approved preference labels. Keep identifiers and staff notes local."""
    staff(request, store_id)
    with db.connect() as connection:
        match = rows(
            connection, "select summary from visits where s=:s and id=:id", s=store_id, id=visit_id
        )
    if not match:
        raise HTTPException(404, "预约不存在")
    tags = [
        tag
        for tag in ("拍照", "游戏", "轻薄", "续航", "旧机", "性价比")
        if tag in match[0]["summary"]
    ]
    focus = "、".join(tags) or "选机体验"
    fallback = {
        "mode": "本地模板",
        "text": f"您好，关于您关注的{focus}，我们可以在门店一起对比体验。您还希望现场了解哪些功能？",
    }
    if not MODEL_KEY:
        return fallback
    try:
        response = _complete(
            headers={"Authorization": "Bearer " + MODEL_KEY},
            json={
                "model": os.getenv("SMARTPICK_MODEL", "qwen-plus"),
                "enable_thinking": False,
                "max_tokens": 160,
                "messages": [
                    {
                        "role": "user",
                        "content": f"给手机体验店导购写一句温和的中文邀约，顾客关注{focus}。提供一项具体的到店体验建议并询问偏好。只输出邀约，80字以内，不提日期、价格、机型、活动、数量、库存或保证。",
                    }
                ],
            },
        )
        response.raise_for_status()
        data = response.json()
        content = safe_model_text(data["choices"][0]["message"]["content"].strip())
        if (
            not content
            or len(content) > 120
            or any(c.isdigit() for c in content)
            or any(
                term in content
                for term in ("保证", "价格", "现货", "优惠", "元", "免费", "库存", "折扣", "¥")
            )
        ):
            return fallback
        return {"mode": "AI 草稿", "text": content}
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return fallback


class FollowUp(BaseModel):
    note: str = Field(min_length=1, max_length=300)


@router.get("/api/staff/{store_id}/notes/{visit_id}")
def notes(store_id: int, visit_id: str, request: Request):
    staff(request, store_id)
    with db.connect() as connection:
        return rows(
            connection,
            "select f.id,f.note,f.created from followups f join visits v on f.visit_id=v.id where v.s=:s and v.id=:id order by f.created desc",
            s=store_id,
            id=visit_id,
        )


@router.post("/api/staff/{store_id}/notes/{visit_id}")
def save_note(store_id: int, visit_id: str, payload: FollowUp, request: Request):
    actor = staff(request, store_id, "visits")
    if not payload.note.strip():
        raise HTTPException(400, "请填写跟进内容")
    with db.begin() as connection:
        if not query(
            connection,
            "insert into followups select :key,id,:note,:created from visits where s=:s and id=:visit_id",
            key=uuid.uuid4().hex,
            note=payload.note.strip(),
            created=time.time_ns() // 1_000_000,
            s=store_id,
            visit_id=visit_id,
        ).rowcount:
            raise HTTPException(404, "预约不存在")
        audit(connection, request, actor, store_id, "visit.note", visit_id)
    return True
