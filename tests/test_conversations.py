import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.advisor import advisor
from backend.advisor.conversations import commit, visitor
from backend.main import app

BASE = "/api/shop/0/chats"


@pytest.fixture
def chat():
    client = TestClient(app)
    client.get("/api/shop/0")
    thread = client.post(BASE).json()
    return client, BASE + "/" + thread["id"]


def ask(client, url, message, revision=0, live=False):
    r = client.post(url + "/stream", json=dict(text=message, revision=revision, live=live))
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    events = [json.loads(line[6:]) for line in r.text.splitlines() if line]
    assert events[0]["kind"] == "status" and events[-1]["kind"] == "done"
    return events[-1]["data"]


def test_isolation_delete_and_revision(chat):
    user, url = chat
    first = ask(user, url, "拍照，预算 6000，256GB")
    assert first["results"][0]["cards"][0]["product"]["name"] == "iPhone 17"
    other = TestClient(app)
    other.get("/api/shop/0")
    assert other.get(url).status_code == 404
    assert other.delete(url).status_code == 404
    assert user.get(url.replace("shop/0", "shop/1")).status_code == 404
    assert user.post(url + "/stream", json={"text": "覆盖历史", "revision": 0}).status_code == 409
    assert user.get(url).json()["turns"] == [first]
    assert user.delete(url).is_success
    assert user.get(url).status_code == 404


def test_explicit_budget_updates_and_scoped_tools(chat):
    user, url = chat
    turn = ask(user, url, "预算6000，256GB，查附近门店和预约时段")
    assert {r["tool"] for r in turn["results"]} == {"nearby", "schedule", "recommend"}
    assert {c["store"] for r in turn["results"] for c in r["cards"]} == {0, 1}
    second = ask(user, url, "改成4500元", 1)
    assert second["needs"] == {"budget": 4500, "capacity": 256}
    assert not second["results"][0]["cards"]
    restored = ask(user, url, "不限预算", 2)
    assert restored["needs"] == {"capacity": 256}
    policy = ask(user, url, "怎么取消预约？", 3)
    assert policy["results"][0]["source"]
    assert policy["needs"] == restored["needs"]


def test_duplicate_commits_and_redaction(chat):
    user, url = chat
    initial = user.get(url).json()
    result = ask(user, url, "我的号码 13800000000，预算5000")
    assert "13800000000" not in str(user.get(url).json())
    assert not commit(initial, result, 0, visitor(user))
    assert len(user.get(url).json()["turns"]) == 1


@pytest.mark.parametrize(
    ("name", "args"),
    [("place_order", {}), ("recommend", {"store_id": 3}), ("compare", {"product_ids": [999]})],
)
def test_untrusted_calls_fall_back(monkeypatch, chat, name, args):
    user, url = chat

    def fake(**options):
        return httpx.Response(
            200,
            request=httpx.Request("POST", "https://example.test"),
            json={
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {"function": {"name": name, "arguments": json.dumps(args)}}
                            ]
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(advisor, "MODEL_KEY", "test")
    monkeypatch.setattr(advisor, "_complete", fake)
    result = ask(user, url, "预算6000，拍照", live=True)
    assert "本地规则" in result["mode"]
    assert [r["tool"] for r in result["results"]] == ["recommend"]
    assert user.get("/api/mine").json() == []


def test_stream_failure_keeps_cards(monkeypatch, chat):
    user, url = chat
    monkeypatch.setattr(advisor, "MODEL_KEY", "test")
    monkeypatch.setattr(
        advisor, "plan_online", lambda *_: ([("recommend", advisor.Arguments(budget=6000))], 33)
    )

    def interrupted(_):
        yield "带上常用的耳机试试。"
        raise httpx.ReadTimeout("test")

    monkeypatch.setattr("backend.advisor.conversations.stream_advice", interrupted)
    result = ask(user, url, "适合拍照", live=True)
    assert result["advice"] and result["results"][0]["cards"]
    assert "中断" in result["trace"][-1]["mode"]
    assert result["tokens"] == 33


def test_parallel_read_keeps_other_results(chat, monkeypatch):
    user, url = chat
    original = advisor.execute_one

    def read(name, state):
        if name == "nearby":
            raise httpx.ReadTimeout("simulated")
        return original(name, state)

    monkeypatch.setattr(advisor, "execute_one", read)
    turn = ask(user, url, "预算6000，查附近门店和预约时段")
    results = {r["tool"]: r for r in turn["results"]}
    assert results["recommend"]["cards"]
    assert results["schedule"]["slots"]
    assert "暂不可用" in results["nearby"]["text"]
    assert any(s["tool"] == "nearby" and s["mode"] == "查询失败" for s in turn["trace"][1:])
    assert user.get(url).json()["turns"][0]["results"] == turn["results"]
    assert user.get("/api/mine").json() == []


@pytest.mark.parametrize("complete", [True, False])
def test_model_stream_telemetry(monkeypatch, chat, caplog, complete):
    import logging

    caplog.set_level(logging.INFO, "uvicorn.error")
    monkeypatch.setattr(advisor, "MODEL_KEY", "test")
    monkeypatch.setattr(
        advisor, "plan_online", lambda *_: ([("recommend", advisor.Arguments(budget=6000))], 33)
    )

    def reply(request):
        frame = dict(choices=[dict(delta=dict(content="试试握持手感。"))])
        usage = dict(usage=dict(prompt_tokens=4, completion_tokens=2, total_tokens=6))
        data = "data: " + json.dumps(frame) + "\n"
        if complete:
            data += "data: " + json.dumps(usage) + "\ndata: [DONE]\n"
        return httpx.Response(200, text=data)

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        monkeypatch.setattr(advisor, "_client", client)
        result = ask(*chat, "适合拍照", live=True)
    assert result["tokens"] == (39 if complete else 33)
    spans = [json.loads(r.message) for r in caplog.records if r.message.startswith("{")]
    attempt = next(s for s in spans if s["operation"] == "ai.attempt")
    root = next(s for s in spans if s["operation"] == "http.request")
    assert attempt["first_token_ms"] >= 0 and attempt["unknown_usage"] != complete
    assert root["model_interrupted"] != complete and not root["interrupted"]
    assert root["first_sse_ms"] <= root["ms"]
    assert root["trace_id"] == attempt["trace_id"]
