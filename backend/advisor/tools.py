import re
import time
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as DatabaseTimeout

from backend.advisor.agent_state import LABELS, AgentState, trace
from backend.advisor.guide import rank
from backend.core.inventory import FeedUnavailable, products
from backend.core.partner import configured
from backend.core.repository import PARTNER_STORE, db, slots, stores
from backend.core.runtime import budget, operation, retry_read
from backend.knowledge.knowledge import answer
from backend.knowledge.knowledge_search import NO_ANSWER


def inventory(store_id: int):
    with db.connect() as conn:
        return products(conn, store_id)


def execute_one(name: str, state: AgentState) -> dict:
    start = time.monotonic()
    sid = state["store_id"]
    needs = state["needs"]
    cards = []
    times = []
    source = ""
    citation = None
    retrieval = ""
    usage = 0
    if name in ("recommend", "nearby"):
        target = sid if name == "recommend" else PARTNER_STORE[sid]
        if target != sid and bool(configured(sid)) != bool(configured(target)):
            raise FeedUnavailable()
        items = inventory(target)
        if (
            not needs
            and not state["previous"]
            and name == "recommend"
            and not re.search("现货|库存|推荐", state["message"])
        ):
            text = "你希望控制在多少元以内？也可以先告诉我最看重的功能。"
        else:
            for pick in rank({"items": items, "needs": needs})["cards"]:
                item = items[pick["id"]]
                cards.append(dict(store=target, reason=pick["reason"], product=item))
            wants_two = bool(re.search("两款|2款", state["message"]))
            if wants_two:
                cards = cards[:2]
            if cards:
                best = cards[0]["product"]
                text = f"{stores[target]}优先看 {best['name']}，{best['gb']} GB，优惠后 ¥{best['price']:,}。"
                if len(cards) > 1:
                    other = cards[1]["product"]
                    text += f" 与 {other['name']} 相差 ¥{abs(best['price'] - other['price']):,}。"
                elif wants_two:
                    text += " 目前只有这一款符合条件的现货。"
            else:
                text = (
                    f"{stores[target]}暂无符合条件的现货，可以调整预算、容量，或输入「不限型号」。"
                )
    elif name == "compare":
        items = inventory(sid)
        indices = state["compare_ids"] or state["previous"][:2]
        for i in indices:
            p = items[i]
            cards.append(dict(store=sid, reason=p["lens"], product=p))
        text = (
            "以下是本店的规格与报价对比，缺货款无法预约。"
            if len(cards) > 1
            else "想对比哪两款手机？请告诉我两个型号。"
        )
    elif name == "schedule":
        with db.connect() as conn:
            times = slots(conn, sid)
        if re.search("今天|今晚|明天|明晚", state["message"]):
            day = datetime.now(timezone(timedelta(hours=8))).date()
            if re.search("明天|明晚", state["message"]):
                day += timedelta(days=1)
            today = day.isoformat()
            times = [
                t
                for t in times
                if t.startswith(today)
                and (not re.search("今晚|明晚", state["message"]) or t[-5:] >= "18:00")
            ]
        times = times[:4]
        text = (
            f"{stores[sid]}可选时段（北京时间），请在商品卡中确认预约。"
            if times
            else "所选日期暂无可预约时段，请改选其他日期。"
        )
    elif name == "trade":
        text = (
            "进入换新估价，补充旧机容量、外观和电池健康度后可查看预估补差。最终抵扣以门店验机为准。"
        )
    else:
        info = answer(sid, state.get("knowledge_question", state["message"]), state["live"])
        source = info["source"]
        text = info["answer"]
        citation = info["citation"]
        retrieval = info["mode"]
        usage = info["tokens"]
    sold_out = (
        name == "recommend"
        and not cards
        and any(
            not p["stock"]
            and p["name"].lower().replace(" ", "") == "iphone" + needs.get("model", "")
            for p in items
        )
    )
    if sold_out:
        text = f"{stores[sid]}这款暂无现货。"
    return dict(
        sold_out=sold_out,
        tool=name,
        text=text,
        cards=cards,
        slots=times,
        source=source,
        citation=citation,
        retrieval=retrieval,
        needs_handoff=name == "policy" and text == NO_ANSWER and not citation,
        step=trace(LABELS[name], start, tool=name, mode=retrieval, tokens=usage),
    )


def execute_read(name: str, state: AgentState) -> dict:
    start = time.monotonic()
    with operation("tool." + name) as span:
        try:
            result = retry_read(lambda: execute_one(name, state))
            span.set_attribute("mode", result["retrieval"])
            if "降级" in result["retrieval"]:
                span.set_attribute("degraded", True)
                budget().degraded = True
            return result
        except (OperationalError, DatabaseTimeout, httpx.HTTPError, FeedUnavailable):
            span.set_attribute("failed", True)
            return unavailable(name, start)


def unavailable(name: str, start: float) -> dict:
    budget().degraded = True
    return dict(
        tool=name,
        failed=True,
        text=f"{LABELS[name]}暂不可用，请稍后重试。",
        cards=[],
        slots=[],
        source="",
        step=trace(LABELS[name], start, tool=name, mode="查询失败", tokens=0),
    )
