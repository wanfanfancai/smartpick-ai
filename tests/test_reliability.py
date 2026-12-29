import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.advisor import advisor
from backend.core import model_client, runtime
from backend.core.repository import db, query
from backend.knowledge import documents
from backend.main import app, create_app

PREF = "/api/shop/0/preferences"


def shopper():
    user = TestClient(app)
    user.get("/api/shop/0")
    return user


def chat(user):
    base = "/api/shop/0/chats"
    return base + "/" + user.post(base).json()["id"]


def ask(user, url, text, revision=0, live=False):
    response = user.post(url + "/stream", json=dict(text=text, revision=revision, live=live))
    last = json.loads(response.text.strip().splitlines()[-1][6:])
    assert last["kind"] == "done"
    return last["data"], response.headers


def test_memory_scope_expiry_and_correction():
    user = shopper()
    data = dict(budget=7000, focus="拍照", consent=True)
    assert user.put(PREF, json={**data, "consent": False}).status_code == 422
    assert user.put(PREF, json={**data, "note": "hidden"}).status_code == 422
    first = user.put(PREF, json=data).json()
    assert user.get(PREF.replace("/0/", "/1/")).json() == first
    assert user.get(PREF.replace("/0/", "/2/")).json() is None
    assert shopper().get(PREF).json() is None
    assert ask(user, chat(user), "推荐")[0]["needs"] == first["needs"]
    data.update(version=first["version"], budget=8000)
    second = user.put(PREF, json=data).json()
    assert user.put(PREF, json=data).status_code == 409
    url = chat(user)
    assert ask(user, url, "推荐")[0]["needs"]["budget"] == 8000
    assert ask(user, url, "预算6000", 1)[0]["needs"]["budget"] == 6000
    assert not user.post(PREF + "/revoke").json()["active"]
    assert ask(user, url, "继续推荐", 2)[0]["needs"] == {"budget": 6000}
    assert ask(user, chat(user), "推荐")[0]["needs"] == {}
    assert user.put(PREF, json={**data, "version": second["version"]}).status_code == 409
    latest = user.get(PREF).json()
    saved = user.put(PREF, json={**data, "version": latest["version"]}).json()
    with db.begin() as conn:
        query(conn, "update preferences set expires=1 where version=:v", v=saved["version"])
    assert ask(user, chat(user), "推荐")[0]["needs"] == {}
    assert user.delete(PREF).is_success
    assert user.get(PREF).json() is None


def test_limits(monkeypatch):
    monkeypatch.setenv("SMARTPICK_VISITOR_RPM", "1")
    monkeypatch.setenv("SMARTPICK_MERCHANT_RPM", "2")
    monkeypatch.setattr("backend.core.traffic.Quotas.clock", staticmethod(lambda: 123.5))
    instance = create_app()
    user = TestClient(instance)
    user.cookies.set("visitor", "a" * 48)
    assert user.get(PREF).is_success
    blocked = user.get(PREF)
    assert blocked.status_code == 429 and int(blocked.headers["retry-after"]) > 0
    other = TestClient(instance)
    other.cookies.set("visitor", "b" * 48)
    assert other.get(PREF.replace("/0/", "/1/")).is_success
    assert TestClient(instance).get(PREF).status_code == 429


def test_429_trace_then_receipt(monkeypatch, caplog):
    user = shopper()
    url = chat(user)
    attempts = []

    def limited(endpoint, **kw):
        attempts.append(kw["timeout"])
        return httpx.Response(
            429, headers={"Retry-After": "0"}, request=httpx.Request("POST", endpoint)
        )

    monkeypatch.setattr(advisor, "MODEL_KEY", "secret-test")
    monkeypatch.setattr("backend.knowledge.knowledge_search.MODEL_KEY", "secret-test")
    monkeypatch.setattr(model_client._client, "post", limited)
    caplog.set_level(logging.INFO, "uvicorn.error")
    turn, headers = ask(user, url, "隐私用例预算6000，退货政策", live=True)
    assert len(attempts) == 3 and "本地规则" in turn["mode"]
    spans = [json.loads(r.message) for r in caplog.records if r.message.startswith("{")]
    spans = [s for s in spans if s["request_id"] == headers["x-request-id"]]
    assert all(s["trace_id"] == headers["x-trace-id"] for s in spans)
    assert {"tool.policy", "rag.search", "tool.recommend"} <= {s["operation"] for s in spans}
    assert any(s.get("failure") == "429" and s["retries"] == 2 for s in spans)
    root = next(s for s in spans if s["operation"] == "http.request")
    assert root["degraded"] and not root["interrupted"] and root["first_sse_ms"] >= 0
    assert [s["attempt"] for s in spans if s["operation"] == "ai.attempt"] == [1, 2, 3]
    assert any("backoff_ms" in s for s in spans)
    assert "隐私用例" not in caplog.text and "secret-test" not in caplog.text
    draft, _ = ask(user, url, "帮我约17明天最早的", 1)
    body = dict(revision=2, card=draft["id"], action="create", nick="测试", consent=True)
    receipt = user.post(url + "/confirm", json=body).raise_for_status().json()
    status = user.get(url + "/confirmation/2/" + draft["id"] + "/create").raise_for_status().json()
    assert status == {"state": "recorded", "receipt": receipt}
    assert user.post(url + "/confirm", json=body).json() == receipt
    assert len(user.get("/api/mine").json()) == 1


@pytest.mark.parametrize("code,delay", [(429, "120"), (403, "0")])
def test_no_retry(code, delay):
    calls = []

    def fail():
        calls.append(1)
        httpx.Response(
            code,
            request=httpx.Request("GET", "https://example.test"),
            headers={"Retry-After": delay},
        ).raise_for_status()

    with pytest.raises(httpx.HTTPStatusError):
        runtime.retry_read(fail)
    assert len(calls) == 1


def test_context_preserves_current(monkeypatch):
    def complete(**kw):
        text = kw["json"]["messages"][-1]["content"]
        payload = json.loads(text)
        assert len(text.encode()) <= 2048 and payload["current"] == "预算5000"
        assert payload["previous_cards"] == [1, 2] and payload["confirmed"]["budget"] == 6000
        assert 0 < len(payload["recent_questions"]) < 30
        raise httpx.ReadTimeout("offline")

    monkeypatch.setattr(advisor, "_complete", complete)
    monkeypatch.setattr(advisor, "MODEL_KEY", "test")
    state = dict(
        store_id=0,
        message="预算5000",
        previous=[1, 2],
        needs={"budget": 6000},
        live=True,
        context=[str(i) + "长" * 200 for i in range(30)],
    )
    assert advisor.decide(state)["needs"]["budget"] == 5000


def test_report_excludes_expired():
    with db.begin() as conn:
        key = documents.insert(
            conn,
            0,
            "星砂寄存",
            [(1, "失效资料星砂寄存凭条有效期为三天。")],
            expiry="2020-01-01",
            seed=True,
        )
    try:
        user = shopper()
        assert user.post("/api/staff/0/login", json={"code": "1234"}).is_success
        report = user.post("/api/staff/0/knowledge/report").json()
        assert report["samples"] == 18
        assert not [r for r in report["rows"] if not r["ok"]]
        assert report["recall3"] == report["grounded"] == report["refusal"] == 1
        assert report["false_refusal"] == 0
        print(json.dumps({k: v for k, v in report.items() if k != "rows"}, ensure_ascii=False))
    finally:
        with db.begin() as conn:
            query(conn, "delete from kb_parts where doc=:key", key=key)
            query(conn, "delete from kb_docs where id=:key", key=key)


def test_expired_turn_has_no_reads(monkeypatch):
    def unexpected(*args):
        pytest.fail("expired read started")

    monkeypatch.setattr(advisor, "execute_one", unexpected)
    token = runtime.current.set(runtime.Budget(0))
    try:
        result = advisor.execute(dict(tools=["recommend", "nearby"], tokens=0, trace=[]))
        assert [step["mode"] for step in result["trace"]] == ["查询失败", "查询失败"]
    finally:
        runtime.current.reset(token)


def test_recent_cards_after_long_conversation():
    user = shopper()
    url = chat(user)
    first, _ = ask(user, url, "推荐两款预算9000")
    ids = [c["product"]["id"] for c in first["results"][0]["cards"]]
    assert len(ids) == 2
    for revision in range(1, 7):
        ask(user, url, "门店退货政策", revision)
    compared, _ = ask(user, url, "对比前两款", 7)
    assert [c["product"]["id"] for c in compared["results"][0]["cards"]] == ids
    assert ask(user, url, "预算改成5000", 8)[0]["needs"]["budget"] == 5000
    assert not ask(user, chat(user), "对比前两款")[0]["results"][0]["cards"]
