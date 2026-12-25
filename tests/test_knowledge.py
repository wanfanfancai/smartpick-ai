import json
from unittest.mock import Mock

from fastapi.testclient import TestClient

from backend.knowledge import knowledge as kb
from backend.main import app

BASE = "/api/staff/0/knowledge"


def client_for(store):
    client = TestClient(app)
    assert client.post(f"/api/staff/{store}/login", json={"code": "1234"}).is_success
    return client


def test_publication():
    client = client_for(0)
    assert not TestClient(app).get(BASE).is_success

    def upload(days, **extra):
        res = client.post(
            BASE,
            data=dict(title="雨伞借用", **extra),
            files={"document": ("loan.md", f"雨伞借用期限为{days}天。超时须联系店员。".encode())},
        )
        assert res.is_success, res.text
        return BASE + "/" + res.json()

    def lookup(store):
        return kb.answer(store, "查资料 雨伞借用期限")["citation"]

    first = upload(3)
    assert not lookup(0)
    assert client.get(first + "/parts").json()[0]["page"] == 1
    assert client_for(2).get(first.replace("/0/", "/2/") + "/parts").status_code == 404
    assert client.patch(first, json={"published": True}).is_success
    assert lookup(1)["version"] == 1 and not lookup(2)
    second = upload(5)
    assert lookup(0)["version"] == 1
    assert client.patch(second, json={"published": True}).is_success
    assert lookup(0)["version"] == 2
    assert client.patch(second, json={"published": False}).is_success
    assert not lookup(0)
    assert (
        client.patch(upload(2, expires="2020-01-01"), json={"published": True}).status_code == 409
    )
    assert (
        client.post(
            BASE, data={"title": "空白"}, files={"document": ("empty.txt", b"  ")}
        ).status_code
        == 422
    )


def test_reference():
    client = client_for(0)
    assert client.get(BASE + "/reference").content.startswith(b"%PDF")
    cases = client.post(BASE + "/eval", json={}).json()
    assert len(cases) == 14
    assert not [c for c in cases if not c["ok"]]
    result = client.post(BASE + "/query", json={"text": "Apple Store 退货期限"}).json()
    assert result["citation"]["page"] == 7 and "授权经销商" in result["answer"]


def test_fabricated_quote(monkeypatch):
    monkeypatch.setattr(kb, "MODEL_KEY", "fake")
    original = kb.search
    monkeypatch.setattr(kb, "search", lambda store, q, live: original(store, q, False))
    response = Mock()
    response.json.return_value = {
        "choices": [{"message": {"content": json.dumps({"quote": "支持无限期无理由退款。"})}}]
    }
    monkeypatch.setattr(kb, "_complete", lambda **kw: response)
    result = kb.answer(0, "iPhone 17 刷新率", True)
    assert "引用不符" in result["mode"]
    assert result["answer"] in result["citation"]["body"] and "无限期" not in result["answer"]
