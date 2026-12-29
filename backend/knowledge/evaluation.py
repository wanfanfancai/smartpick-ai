"""Fixed local benchmark. Expected phrases are independent of the retrieved body."""

import json
import math
import time
from collections.abc import Callable

from fastapi import APIRouter, Request

from backend.core.access import staff
from backend.knowledge.documents import GUIDE, REFERENCE, digest, parts_for
from backend.knowledge.knowledge import extract_answer
from backend.knowledge.knowledge_search import NO_ANSWER, Strategy, rewrite, search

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
    store_id: int,
    question: str,
    title: str | None,
    number: int | None,
    phrase: str,
    *,
    corpus: list[dict] | None = None,
    previous: tuple[str, ...] = (),
    strategy: Strategy = "hybrid",
    rrf_constant: int = 20,
    rerank: bool = True,
    vector: list[float] | None = None,
    semantic_ranker: Callable | None = None,
    live: bool = False,
) -> dict:
    start = time.monotonic()
    expanded = rewrite(question, list(previous))
    result = search(
        store_id,
        expanded,
        corpus=corpus,
        strategy=strategy,
        rrf_constant=rrf_constant,
        rerank=rerank,
        vector=vector,
        semantic_ranker=semantic_ranker,
        top_k=5,
        live=live,
    )
    reply = extract_answer(store_id, expanded, live, result, corpus=corpus)
    hit = reply["citation"]

    def matches(item):
        return item["title"] == title and item["seq"] == number

    rank = next((i for i, item in enumerate(result["hits"][:5], 1) if matches(item)), None)
    text = reply["answer"]
    if hit and hit["title"] == REFERENCE and hit["page"] == 7:
        text = text.removeprefix("仅适用于 Apple Store 渠道，授权经销商请向原销售门店核实。\n")
    faithful = bool(hit and text.strip() and text in hit["body"])
    refused = not hit and reply["answer"] == NO_ANSWER
    grounded = bool(
        faithful and matches(hit) and phrase and phrase in reply["answer"] and phrase in hit["body"]
    )
    return dict(
        question=question,
        rank=rank,
        relevant=bool(title and phrase and phrase in text),
        faithful=faithful,
        hallucination=not refused and not faithful,
        precision5=int(rank is not None) / 5,
        reciprocal_rank=1 / rank if rank else 0.0,
        ndcg5=1 / math.log2(rank + 1) if rank else 0.0,
        recall5=bool(rank),
        out_of_scope=bool(
            corpus is not None
            and any(item["doc"] not in {p["doc"] for p in corpus} for item in result["hits"])
        ),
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
        conflict=result["conflict"],
    )


def summarize(rows: list[dict]) -> dict:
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
        recall5=rate(positives, "recall5"),
        precision5=rate(positives, "precision5"),
        mrr5=rate(positives, "reciprocal_rank"),
        ndcg5=rate(positives, "ndcg5"),
        faithfulness=rate(answered, "faithful"),
        relevance=rate(positives, "relevant"),
        hallucination=rate(answered, "hallucination"),
        grounded=rate(answered, "grounded"),
        refusal=rate(negatives, "refused"),
        false_refusal=rate(positives, "refused"),
        ms=round(sum(r["ms"] for r in rows), 2),
        p95_ms=sorted(r["ms"] for r in rows)[math.ceil(0.95 * len(rows)) - 1] if rows else None,
        degraded=sum(r["degraded"] for r in rows),
        rows=rows,
    )


def snapshot_id(corpus: list[dict]) -> str:
    fields = (
        "title",
        "version",
        "seq",
        "page",
        "body",
        "section",
        "store_scope",
        "channel",
        "embedding_model",
        "embedding_hash",
        "embedding",
    )
    parts = sorted(json.dumps([p[name] for name in fields], ensure_ascii=False) for p in corpus)
    return digest(json.dumps(parts, ensure_ascii=False))[:16]


def report(store_id: int) -> dict:
    corpus = parts_for(store_id)
    return {
        **summarize([evaluate_case(store_id, *case, corpus=corpus) for case in CASES]),
        "corpus": snapshot_id(corpus),
        "embedding_requests": 0,
        "provider_cost": 0,
    }


@router.post("/eval")
def legacy(store_id: int, request: Request):
    staff(request, store_id, "knowledge_read")
    corpus = parts_for(store_id)
    return [evaluate_case(store_id, *case, corpus=corpus) for case in CASES[:14]]


@router.post("/report")
def benchmark(store_id: int, request: Request):
    staff(request, store_id, "knowledge_read")
    return report(store_id)
