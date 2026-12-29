import os
import time
from typing import TypedDict

MODEL = os.getenv("SMARTPICK_MODEL", "qwen-plus")
LABELS = {
    "recommend": "商品筛选与计价",
    "compare": "规格对比",
    "nearby": "同商家库存",
    "schedule": "查询可预约时段",
    "policy": "核对门店政策",
    "trade": "换新指引",
}


class AgentState(TypedDict, total=False):
    store_id: int
    message: str
    needs: dict
    previous: list[int]
    live: bool
    tools: list[str]
    compare_ids: list[int]
    mode: str
    tokens: int
    results: list[dict]
    trace: list[dict]
    context: list[str]
    changes: dict
    fallback: str
    knowledge_question: str


def trace(name: str, start: float, **extra):
    return dict(name=name, ms=round(1000 * (time.monotonic() - start)), **extra)
