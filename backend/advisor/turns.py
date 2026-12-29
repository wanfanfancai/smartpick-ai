import time
import uuid
from collections.abc import Iterator

import httpx
from pydantic import BaseModel, Field, field_validator

from backend.advisor import preferences, workflow
from backend.advisor.advice import stream_advice
from backend.advisor.advisor import agent
from backend.advisor.agent_state import MODEL, AgentState, trace
from backend.advisor.chat_repository import commit
from backend.advisor.chat_service import booking_turn
from backend.core.repository import db
from backend.core.runtime import budget
from backend.core.security import redact, suspicious
from backend.knowledge.knowledge_search import rewrite
from backend.visits import booking


class Turn(BaseModel):
    text: str = Field(min_length=1, max_length=350)
    live: bool = False
    revision: int = Field(ge=0)

    @field_validator("text")
    @classmethod
    def clean_text(cls, text: str) -> str:
        clean = redact(text.strip())
        if not clean:
            raise ValueError("empty message")
        return clean


def process(
    store_id: int, who: str, chat: dict, payload: Turn, visitor_id: str
) -> Iterator[tuple[str, object]]:
    started = time.monotonic()
    turns = chat["turns"]
    with db.connect() as conn:
        history = turns
        if (
            turns
            and turns[-1]["results"]
            and workflow.stage(turns[-1]["results"][0])
            and not chat.get("pending_task")
        ):
            history = [*turns, {"results": []}]
        result = booking.plan(conn, store_id, visitor_id, history, payload.text)
    if result:
        yield ("status", "正在核对预约信息")
        turn = booking_turn(payload.text, chat, result, started)
        if commit(chat, turn, store_id, who):
            yield ("done", turn)
        else:
            yield ("error", "会话已变更，请重新打开对话")
        return
    previous = next(
        (
            [card["product"]["id"] for card in result["cards"]]
            for t in reversed(turns)
            for result in t["results"]
            if result["cards"]
        ),
        [],
    )
    context = [redact(t["question"]) for t in turns[-32:] if not suspicious(t["question"])]
    state: AgentState = {
        "store_id": store_id,
        "message": payload.text,
        "needs": preferences.effective(store_id, who, turns),
        "previous": previous,
        "context": context,
        "knowledge_question": rewrite(payload.text, context[-2:]),
        "live": payload.live,
    }
    yield ("status", "正在理解本轮需求")
    for update in agent.stream(state, stream_mode="updates", config={"recursion_limit": 5}):
        if budget().cancelled.is_set():
            return
        for node, change in update.items():
            state.update(change)
            if node == "plan":
                yield ("plan", {"tools": state["tools"], "mode": state["mode"]})
            else:
                yield ("results", state["results"])
                if state.get("fallback"):
                    yield (
                        "status",
                        "本店缺货，正在查询同商户门店"
                        if state["fallback"] == "nearby"
                        else "其他门店暂不可用，正在核对本店库存",
                    )
    advice = ""
    generated = 0
    start = time.monotonic()
    failed = False
    try:
        for chunk in stream_advice(state):
            if isinstance(chunk, int):
                generated = chunk
            else:
                advice += chunk
                yield ("delta", chunk)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        budget().degraded = True
        budget().model_interrupted = True
        failed = True
    if generated or failed or advice:
        state["trace"].append(
            trace(
                "体验建议",
                start,
                tokens=generated,
                mode="中断，保留业务结果" if failed else "在线生成",
            )
        )
    turn = dict(
        id=uuid.uuid4().hex,
        question=payload.text,
        needs=state["needs"],
        overrides={**preferences.overrides(turns), **state["changes"]},
        overrides_explicit=True,
        results=state["results"],
        mode=state["mode"],
        model=MODEL if state["mode"] == "Qwen 工具调用" else None,
        trace=state["trace"],
        advice=advice,
        tokens=state["tokens"] + generated,
        ms=round((time.monotonic() - started) * 1000),
    )
    if commit(chat, turn, store_id, who):
        yield ("done", turn)
    else:
        yield ("error", "会话已变更，请重新打开对话")
