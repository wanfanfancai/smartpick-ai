"""Server-owned booking state. Only explicit card actions can change visits."""

import re
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from backend.core.inventory import FeedUnavailable, products
from backend.core.partner import configured
from backend.core.repository import PARTNER_STORE, catalog, rows, slots, stores
from backend.core.schemas import Booking
from backend.visits.visit_service import create_visit, transition

ACTIVE = ("待确认", "已确认")


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(gt=0)
    card: str = Field(pattern=r"^[a-f0-9]{32}$")
    action: Literal["create", "cancel"]
    nick: str = Field(default="", max_length=16)
    consent: StrictBool = False


def result(tool: str, text: str, **data) -> dict:
    return dict(tool=tool, text=text, cards=[], slots=[], source="", **data)


def period(text: str) -> dict:
    match = re.search(r"\d{4}-\d\d-\d\d|后天|后晚|明天|明晚|今天|今晚", text)
    if not match:
        return {}
    day = match[0]
    if not day[0].isdigit():
        today = datetime.now(timezone(timedelta(hours=8))).date()
        day = (today + timedelta(days="今明后".index(day[0]))).isoformat()
    return dict(day=day, evening="晚" in text)


def model_id(text: str) -> int | None:
    name = re.sub(r"\d{4}-\d\d-\d\d|\d{1,2}[:：]\d\d", "", text.lower())
    name = re.sub(r"\s", "", name)
    match = re.search(r"(?<![\d:-])(17promax|17pro|17|16e|16|air)(?![\d:点时])", name)
    if match:
        return next(i for i, p in enumerate(catalog) if p[0].lower().replace(" ", "") == match[0])
    return None


def ordinal(text: str) -> int | None:
    match = re.search(r"第([一二三四五六七八九]|\d{1,3})(?:款|个|条|台|笔|单)?", text)
    if match:
        n = match[1]
        return int(n) - 1 if n.isdigit() else "一二三四五六七八九".index(n)
    return None


def visit_list(conn, who: str, text: str, turns: list, previous: dict) -> dict:
    visits = rows(
        conn,
        "select id,s,i,slot,status,price from visits where owner=:o order by created desc,id",
        o=who,
    )
    for v in visits:
        v.update(name="iPhone " + catalog[v["i"]][0], gb=catalog[v["i"]][3])
    cancel = "取消" in text or (previous.get("selecting") and ordinal(text) is not None)
    if not cancel:
        return result("mine", "你的预约记录" if visits else "你还没有预约。", visits=visits)
    index = ordinal(text)
    if index is not None:
        listed = previous.get("visits", visits)
        target = listed[index]["id"] if 0 <= index < len(listed) else None
        visits = [v for v in visits if v["id"] == target]
    elif "刚才" in text:
        last = next(
            (
                r["receipt"]
                for t in reversed(turns)
                for r in t["results"]
                if r.get("tool") == "created"
            ),
            None,
        )
        if last:
            visits = [v for v in visits if v["id"] == last]
    else:
        i = model_id(text)
        day = period(text).get("day", "")
        visits = [
            v
            for v in visits
            if v["status"] in ACTIVE and (i is None or i == v["i"]) and v["slot"].startswith(day)
        ]
    if len(visits) == 1:
        v = visits[0]
        if v["status"] not in ACTIVE:
            return result("mine", f"该预约状态为{v['status']}，无需或无法取消。", visits=visits)
        return result("cancel", "请核对要取消的预约，确认后将释放时段。", target=v)
    return result(
        "mine",
        "请选择要取消的预约。" if visits else "没有匹配的可取消预约。",
        visits=visits,
        selecting=bool(visits),
    )


def alternatives(conn, sid: int, item: dict) -> list[dict]:
    """Only suggest a change. The user chooses before preview re-reads the offer."""
    other = PARTNER_STORE[sid]
    try:
        partner = (
            products(conn, other)[item["id"]]
            if bool(configured(other)) == bool(configured(sid))
            else None
        )
    except FeedUnavailable:
        partner = None
    local = sorted(
        (p for p in products(conn, sid) if p["stock"] and p["id"] != item["id"]),
        key=lambda p: (p["price"] > item["price"], abs(item["price"] - p["price"])),
    )
    options = ([partner] if partner and partner["stock"] else []) + local[:2]
    return [
        dict(s=p["s"], i=p["id"], name=p["name"], gb=p["gb"], price=p["price"]) for p in options
    ]


def preview(conn, draft: dict, prefix: str = "") -> dict:
    sid = draft["s"]
    available = slots(conn, sid)
    options = [
        t
        for t in available
        if t.startswith(draft.get("day", "")) and (not draft.get("evening") or t[-5:] >= "18:00")
    ]
    slot = draft.get("slot")
    if slot and slot not in options:
        prefix += "原时段已满或不可用，请重新选择。"
        draft.pop("slot", None)
    if draft.pop("earliest", False) and options:
        draft["slot"] = options[0]
    i = draft.get("i")
    item = products(conn, sid)[i] if i is not None else None
    if item:
        draft.update(name=item["name"], gb=item["gb"], price=item["price"], v=item["v"])
    if not draft["booking"]:
        message = "可选时段（北京时间）。说「帮我约最早的那个」即可继续。"
        tool = "schedule"
    elif not item:
        message = "想体验哪一款？请回复机型或推荐列表中的序号。"
        tool = "draft"
    elif not item["stock"]:
        message = "这款暂无现货，请换机型或门店。"
        tool = "draft"
    elif not draft.get("slot"):
        message = "请选择到店时间（北京时间），也可以直接回复新机型或门店。"
        tool = "draft"
    else:
        return result("confirm", prefix + "请核对预约信息，确认提交后才会生成预约。", draft=draft)
    if not options and (not item or item["stock"]):
        message = (
            "所选时间暂无可约时段。"
            + ("以下是其他时段。" if available else "请稍后再试。")
            + ("请先选机型。" if not item and draft["booking"] else "")
        )
    out = result(tool, prefix + message, draft=draft)
    if tool == "draft" and item and not item["stock"]:
        out["alternatives"] = alternatives(conn, sid, item)
        if out["alternatives"]:
            out["text"] += "请选择下方方案，或回复「第一个方案」继续核价。"
    if tool == "schedule" or item and item["stock"]:
        out["slots"] = (options or available)[:8]
    return out


def plan(conn, sid: int, who: str, turns: list, text: str) -> dict | None:
    last = turns[-1]["results"][0] if turns and turns[-1]["results"] else {}
    old = last.get("draft", {})
    if re.search("怎么取消|如何取消|取消规则|取消政策|取消费用|预约政策|能否取消", text):
        return None
    if re.search(
        "停止任务|结束任务|放弃预约|放弃草稿|放弃取消|不约了|先不约|不要预约|不取消了", text
    ):
        return result("discard", "已结束本次操作，已有预约保持不变。")
    index = ordinal(text)
    if re.search(
        "我的预约|查.*预约记录|查[看询]预约(?!时段)|取消.*预约|取消刚才|取消第|^取消$", text
    ) or (last.get("selecting") and index is not None):
        return visit_list(conn, who, text, turns, last)
    if re.search("推荐|预算|对比|查资料|政策|保修|退换|换新", text):
        return None
    return plan_draft(conn, sid, turns, text, last, old, index)


def plan_draft(
    conn, sid: int, turns: list, text: str, last: dict, old: dict, index: int | None
) -> dict | None:
    day = period(text)
    clock = re.search(r"(?<!\d)([01]?\d|2[0-3])[:：点时]([0-5]\d)?", text)
    model = model_id(text)
    shop = next((n for n, name in enumerate(stores) if name[:2] in text), None)
    if "本店" in text:
        shop = sid
    elif re.search("换.*店|其他店|另一家店", text) and shop is None:
        shop = PARTNER_STORE[old.get("s", sid)]
    inquiry = bool(
        re.search(
            "能预?约|可以预?约|可预?约|能不能约|还有.*时段|哪些时段|查.*时段|有空|能不能预订", text
        )
    )
    start = bool(
        re.search(
            "帮我.*约|我要约|我想约|帮忙约|想预约|要预约|^预约(?:体验|到店|今天|明天|今晚|明晚|$)|^约(?!束)|安排.*体验|最早|确认预约|选时段",
            text,
        )
    )
    follow = bool(
        old
        and (
            day
            or clock
            or model is not None
            or index is not None
            or shop is not None
            or "修改信息" in text
        )
    )
    if not (inquiry or start or follow or day and index is not None):
        return None
    if shop is not None and shop not in (sid, PARTNER_STORE[sid]):
        return result("draft", "请选择当前商户的门店，跨商户预约请先切换门店。")
    cards = next((r["cards"] for t in reversed(turns) for r in t["results"] if r["cards"]), [])
    draft = dict(old)
    time_index = index is not None and (
        re.search("时段|时间", text)
        or ("第" in text and "个" in text and old.get("i") is not None and last.get("slots"))
    )
    if index is not None and last.get("alternatives") and not time_index:
        if not 0 <= index < len(last["alternatives"]):
            return result(
                "draft", "请选择列表中的方案。", draft=draft, alternatives=last["alternatives"]
            )
        option = last["alternatives"][index]
        model, shop = option["i"], option["s"]
        index = None
    if index is not None and not time_index:
        if 0 <= index < len(cards):
            model = cards[index]["product"]["id"]
            if shop is None and not old:
                shop = cards[index]["store"]
        else:
            return result("draft", "找不到对应商品，请直接告诉我机型。")
    if model is None and "i" not in draft and len(cards) == 1:
        model = cards[0]["product"]["id"]
        if shop is None and not old:
            shop = cards[0]["store"]
    if shop is not None and shop not in (sid, PARTNER_STORE[sid]):
        raise HTTPException(409, "门店不属于当前商户")
    if model is not None:
        draft["i"] = model
    draft.update(
        s=shop if shop is not None else draft.get("s", sid),
        booking=not inquiry and (start or bool(old.get("booking")) or bool(clock)),
    )
    if bool(configured(draft["s"])) != bool(configured(sid)):
        return result("draft", "两店库存来源不同，请切换门店后再预约。")
    if "修改信息" in text:
        draft.pop("day", None)
        draft.pop("evening", None)
    if day or "修改信息" in text:
        draft.pop("slot", None)
        draft.update(day)
    issue = choose_time(draft, last, text, clock, index if time_index else None)
    if issue:
        return result("draft", issue, draft=draft)
    return preview(conn, draft)


def choose_time(
    draft: dict, last: dict, text: str, clock: re.Match | None, index: int | None
) -> str | None:
    """Resolve an ordinal only against previously displayed slots."""
    if index is not None:
        if not 0 <= index < len(last.get("slots", [])):
            draft.pop("slot", None)
            return "没找到对应时段，请告诉我具体日期和时间。"
        draft.update(period(last["slots"][index]), slot=last["slots"][index], booking=True)
    elif clock:
        hour = int(clock[1])
        if hour < 12 and (draft.get("evening") or re.search("下午|晚上", text)):
            hour += 12
        if not draft.get("day"):
            return "请告诉我具体日期和时间，例如明天 14:00。"
        draft["slot"] = f"{draft['day']} {hour:02}:{clock[2] or '00'}"
    elif "最早" in text:
        draft["earliest"] = True
    return None


def refresh(conn, who: str, card: dict) -> dict | None:
    """Re-read mutable facts. Never create or cancel a visit on resume."""
    if draft := card.get("draft"):
        fresh = preview(conn, dict(draft))
        fields = ("tool", "draft", "slots", "alternatives")
        if any(fresh.get(k) != card.get(k) for k in fields):
            fresh["text"] = "库存、报价或时段已更新，未提交。" + fresh["text"]
            return fresh
    elif target := card.get("target"):
        current = rows(
            conn, "select status from visits where id=:id and owner=:o", id=target["id"], o=who
        )
        if not current or current[0]["status"] != target["status"]:
            return result("discard", "预约状态已更新，请重新查询我的预约。")
    elif card.get("selecting"):
        fresh = visit_list(conn, who, "取消预约", [], {})
        if fresh != card:
            return fresh
    return None


def confirm(conn, who: str, card: dict, payload: Confirmation) -> dict:
    if payload.action == "cancel" and card["tool"] == "cancel":
        target = card["target"]
        matches = rows(
            conn, "select * from visits where owner=:o and id=:id", o=who, id=target["id"]
        )
        if not matches:
            raise HTTPException(404, "找不到预约")
        transition(conn, matches[0], "已取消")
        return result("cancelled", f"预约 {target['id']} 已取消。", receipt=target["id"])
    if payload.action != "create" or card["tool"] != "confirm":
        raise HTTPException(409, "确认卡已失效")
    d = card["draft"]
    if not payload.nick.strip() or not payload.consent:
        raise HTTPException(400, "需要昵称和授权")
    booking = Booking(
        i=d["i"],
        v=d["v"],
        slot=d["slot"],
        key=payload.card,
        nick=payload.nick.strip(),
        consent=payload.consent,
        summary="AI 导购 · 到店体验",
    )
    try:
        visit = create_visit(conn, d["s"], booking, who)
    except HTTPException as exc:
        if exc.status_code != 409:
            raise
        return preview(conn, dict(d), "库存、报价或时段已变化，未提交。请重新核对。")
    return result("created", f"预约 {visit} · 待确认。可在「我的预约」查看。", receipt=visit)
