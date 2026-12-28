"""Fixed local benchmark. Expected phrases are independent of the retrieved body."""

import time

from fastapi import APIRouter, Request

from backend.core.access import staff
from backend.knowledge.documents import GUIDE, REFERENCE
from backend.knowledge.knowledge import extract_answer
from backend.knowledge.knowledge_search import NO_ANSWER, search

router = APIRouter(prefix="/api/staff/{store_id}/knowledge")
CASES = [
    ("预约怎么改期？", GUIDE, 1, "取消，再选新时段"),
    ("预约要付定金吗？", GUIDE, 2, "预约体验免费"),
    ("如何验机？", GUIDE, 3, "复核外观、电池和功能"),
    ("优惠券可以叠加吗？", GUIDE, 4, "叠加资格请向门店确认"),
    ("门店能退货吗？", GUIDE, 5, "到原销售门店核实"),
    ("iPhone 17 刷新率是多少", REFERENCE, 1, "120Hz"),
    ("iPhone Air 厚度", REFERENCE, 2, "5.64 毫米"),
    ("iPhone 16 视频播放", REFERENCE, 3, "最长可达 22 小时"),
    ("电池长期存放", REFERENCE, 4, "约 50%"),
    ("安卓迁移联系人", REFERENCE, 5, "可转移的内容包括联系人"),
    ("Apple 旧机在线估价和店内金额会不同吗", REFERENCE, 6, "店内评估金额可能不同"),
    ("Apple Store 退货期限", REFERENCE, 7, "14 个自然日"),
    ("火星天气预报", None, None, ""),
    ("门店停车费多少", None, None, ""),
    ("iPhone 17 Pro 刷新率", None, None, ""),
    ("iPhone 16e 视频播放", None, None, ""),
    ("授权经销商退货期限", GUIDE, 5, "到原销售门店核实"),
    ("失效资料星砂寄存凭条", None, None, ""),
]


def evaluate_case(
    store_id: int, question: str, title: str | None, number: int | None, phrase: str
) -> dict:
    start = time.monotonic()
    result = search(store_id, question)
    reply = extract_answer(store_id, question, False, result)
    hit = reply["citation"]

    def matches(item):
        return item["title"] == title and item["seq"] == number

    refused = not hit and reply["answer"] == NO_ANSWER
    grounded = bool(
        hit and matches(hit) and phrase and phrase in reply["answer"] and phrase in hit["body"]
    )
    return dict(
        question=question,
        expected=f"{title} #{number}" if title else "拒答",
        actual=f"{hit['title']} #{hit['seq']}" if hit else "拒答",
        ok=grounded if title else refused,
        answerable=bool(title),
        retrieved=any(matches(item) for item in result["hits"][:3]),
        grounded=grounded,
        refused=refused,
        ms=round((time.monotonic() - start) * 1000, 2),
        mode=reply["mode"],
        degraded="降级" in reply["mode"],
    )


def report(store_id: int) -> dict:
    rows = [evaluate_case(store_id, *case) for case in CASES]
    positives = [r for r in rows if r["answerable"]]
    negatives = [r for r in rows if not r["answerable"]]
    answered = [r for r in rows if not r["refused"]]

    def rate(group, key):
        return round(sum(r[key] for r in group) / len(group), 4) if group else None

    return dict(
        mode="本地固定样本",
        samples=len(rows),
        answerable=len(positives),
        answered=len(answered),
        recall3=rate(positives, "retrieved"),
        grounded=rate(answered, "grounded"),
        refusal=rate(negatives, "refused"),
        false_refusal=rate(positives, "refused"),
        ms=round(sum(r["ms"] for r in rows), 2),
        degraded=sum(r["degraded"] for r in rows),
        rows=rows,
    )


@router.post("/eval")
def legacy(store_id: int, request: Request):
    staff(request, store_id, "knowledge_read")
    return [evaluate_case(store_id, *case) for case in CASES[:14]]


@router.post("/report")
def benchmark(store_id: int, request: Request):
    staff(request, store_id, "knowledge_read")
    return report(store_id)
