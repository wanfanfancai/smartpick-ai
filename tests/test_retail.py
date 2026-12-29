import uuid

import pytest
from fastapi.testclient import TestClient

from backend.main import app


@pytest.mark.parametrize(
    ("battery", "functional", "expected"),
    [(85, True, 930), (80, True, 830), (79, True, 710), (90, False, None)],
)
def test_credit(battery, functional, expected):
    response = TestClient(app).post(
        "/api/shop/0/estimate",
        json=dict(model=13, capacity=128, wear="轻微划痕", battery=battery, functional=functional),
    )
    assert response.json()["credit"] == expected


def test_reject_photo_before_upload(monkeypatch):
    def forbidden(**kwargs):
        raise AssertionError("unapproved image reached external service")

    monkeypatch.setattr("backend.core.model_client.MODEL_KEY", "mock")
    monkeypatch.setattr("backend.core.model_client.complete", forbidden)
    client = TestClient(app)
    for consent in (True, False):
        assert (
            client.post(
                "/api/shop/0/inspect", json={"image": "not jpeg", "consent": consent}
            ).status_code
            == 400
        )


def test_policy_preserves_needs():
    data = (
        TestClient(app)
        .post("/api/shop/1/ask", json={"text": "可以改期吗", "prior": {"budget": 4000}})
        .json()
    )
    assert data["needs"] == {"budget": 4000}
    assert "预约与改期" in data["source"]


def test_store_metrics_and_notes():
    user = TestClient(app)
    agent = TestClient(app)
    shop = "/api/shop/2"
    work = "/api/staff/2"
    initial = user.get(shop).json()
    for _ in range(2):
        user.post(shop + "/ask", json={"text": "拍照"})
    visit = user.post(
        shop + "/visits",
        json={
            "key": str(uuid.uuid4()),
            "slot": initial["slots"][0],
            "nick": "顾客",
            "consent": True,
            "summary": "拍照",
            "i": 0,
            "v": 1,
        },
    ).json()
    url = work + "/notes/" + visit
    assert user.get(url).status_code == 403
    agent.post(work + "/login", json={"code": "1234"})
    assert agent.post(url, json={"note": "  "}).status_code == 400
    assert agent.post(url, json={"note": "等待到店"}).is_success
    assert agent.get(url).json()[0]["note"] == "等待到店"
    stats = agent.get(work).json()["insights"]
    assert stats["visitors"] == stats["matched"] == stats["booked"] == 1
    assert stats["arrived"] == 0
    assert user.patch(shop + "/visits/" + visit, json={"status": "已取消"}).is_success
    assert agent.get(work).json()["insights"]["booked"] == 0
    agent.post("/api/staff/1/login", json={"code": "1234"})
    assert agent.get(url).status_code == 403
    assert agent.post("/api/staff/1/notes/" + visit, json={"note": "跨店"}).status_code == 404
