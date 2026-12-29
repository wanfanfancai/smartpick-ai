import json
import re

from backend.advisor.agent_state import MODEL, AgentState
from backend.core import model_client
from backend.core.runtime import budget
from backend.core.security import safe_model_text


def stream_advice(state: AgentState):
    """Stream optional qualitative guidance. Numbers and commercial terms stay in tool cards."""
    picks = next(
        (
            r["cards"]
            for r in state["results"]
            if r["tool"] in ("compare", "recommend") and r["cards"]
        ),
        [],
    )
    if not picks or state["mode"] != "Qwen 工具调用":
        return
    facts = [
        {k: card["product"][k] for k in ("lens", "chip", "weight", "hours", "gb")} for card in picks
    ]
    payload = {
        "model": MODEL,
        "temperature": 0.2,
        "enable_thinking": False,
        "max_tokens": 180,
        "messages": [
            {
                "role": "system",
                "content": "用简短中文给出一条具体的到店体验建议，围绕偏好说明怎么实际比较这些商品。仅输出两句建议，不要编号、数字、型号、价格、库存、营销承诺或表格。",
            },
            {
                "role": "user",
                "content": json.dumps(
                    {"偏好": state["needs"].get("focus", "均衡"), "规格": facts}, ensure_ascii=False
                ),
            },
        ],
    }
    if not budget().remaining():
        return
    sentence = ""
    for chunk in model_client.stream(payload):
        if isinstance(chunk, int):
            yield chunk
            continue
        sentence += chunk
        while match := re.search("[。！？\n]", sentence):
            part, sentence = sentence[: match.end()], sentence[match.end() :]
            if clean := safe_model_text(part.strip()):
                if not re.search(r"[\d¥元]|库存|价格|承诺|赠送|免费|已预约|折扣|优惠", clean):
                    yield clean
