import hashlib
import os
import secrets
import time
import uuid

from fastapi import APIRouter, Request, Response

from backend.advisor.guide import guide
from backend.core import model_client
from backend.core.access import demo_enabled, visitor_token
from backend.core.inventory import products
from backend.core.repository import db, query, slots, store, stores
from backend.core.schemas import Ask
from backend.core.security import redact, require_safe_question
from backend.knowledge.knowledge import answer
from backend.knowledge.knowledge_search import knowledge_intent
from backend.knowledge.policies import policy_for

router = APIRouter()


@router.get("/api/shop/{store_id}")
def shop(store_id: int, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if not visitor_token(request):
        response.set_cookie(
            "visitor",
            secrets.token_hex(24),
            httponly=True,
            samesite="strict",
            secure=os.getenv("SMARTPICK_SECURE_COOKIES") == "1",
            max_age=2592000,
        )
    with db.connect() as connection:
        return dict(
            stores=stores,
            items=products(connection, store(store_id)),
            slots=slots(connection, store_id),
            live=model_client.enabled(),
            demo=demo_enabled(),
        )


@router.post("/api/shop/{store_id}/ask")
def ask(store_id: int, a: Ask, request: Request):
    require_safe_question(a.text)
    a.text = redact(a.text)
    start = time.monotonic()
    with db.connect() as connection:
        items = products(connection, store(store_id))
    if policy_for(a.text) or knowledge_intent(a.text):
        policy = answer(store_id, a.text, a.live)
        return dict(
            mode="资料问答",
            needs=a.prior.model_dump(exclude_none=True),
            cards=[],
            response=policy["answer"],
            source=policy["source"],
            citation=policy["citation"],
            retrieval=policy["mode"],
        )
    result = guide.invoke(
        dict(text=a.text, prior=a.prior.model_dump(exclude_none=True), items=items, live=a.live)
    )
    call_id = uuid.uuid4().hex
    with db.begin() as connection:
        visitor = visitor_token(request)
        if visitor:
            query(
                connection,
                "insert into consultations values(:id,:s,:visitor,:focus,:matched,:created)",
                id=call_id,
                s=store_id,
                visitor=hashlib.sha256(visitor.encode()).hexdigest(),
                focus=result["needs"].get("focus", "综合"),
                matched=int(bool(result["cards"])),
                created=int(time.time()),
            )
        query(
            connection,
            "insert into calls values(:id,:s,:m,:ms,:t)",
            id=call_id,
            s=store_id,
            m=result["mode"],
            ms=int((time.monotonic() - start) * 1000),
            t=result["usage"],
        )
    return {k: result[k] for k in ["mode", "needs", "cards", "response"]}
