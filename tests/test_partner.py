import hmac
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.core.inventory import apply_feed
from backend.core.partner import DeliveryError, configured
from backend.core.repository import db, query, rows
from backend.integrations.retail import RetailAPI
from backend.main import app
from backend.visits.outbox import dispatch, reconcile


@pytest.fixture
def partner(monkeypatch):
    with db.connect() as conn:
        original = rows(conn, "select * from offers where s=3")
    with subprocess.Popen(
        [sys.executable, str(Path(__file__).with_name("partner_server.py"))],
        stdout=subprocess.PIPE,
        text=True,
    ) as proc:
        try:
            url = f"http://127.0.0.1:{int(proc.stdout.readline())}"
            monkeypatch.setenv(
                "SMARTPICK_PARTNER_3",
                json.dumps(
                    dict(
                        url=url,
                        tenant="acme",
                        branch="north",
                        token="synthetic",
                        secret="a" * 32,
                        skus=[f"x{i}" for i in range(6)],
                    )
                ),
            )
            cfg = configured(3)
            with httpx.Client(base_url=url, trust_env=False) as client, TestClient(app) as user:
                api = RetailAPI(cfg, client)
                assert user.get("/api/shop/3").status_code == 503
                snapshot = api.pull()
                with db.begin() as conn:
                    assert apply_feed(conn, 3, cfg, snapshot) == "applied"
                yield cfg, api, user, snapshot
        finally:
            proc.terminate()
            with db.begin() as conn:
                query(
                    conn,
                    "delete from visits where id in (select visit from visit_outbox where s=3)",
                )
                for table in ("visit_outbox", "partner_feed", "partner_events"):
                    query(conn, f"delete from {table} where s=3")
                for item in original:
                    query(
                        conn,
                        "update offers set base=:base,discount=:discount,stock=:stock,v=:v where s=:s and i=:i",
                        **item,
                    )


def webhook(user, data, stamp=None, secret="a" * 32):
    raw = json.dumps(data).encode()
    stamp = stamp or str(int(time.time()))
    mac = hmac.digest(secret.encode(), f"{stamp}.3.".encode() + raw, "sha256").hex()
    return user.post(
        "/api/partner/3/offers", content=raw, headers={"X-Timestamp": stamp, "X-Signature": mac}
    )


def booking(user):
    data = user.get("/api/shop/3").raise_for_status().json()
    product = data["items"][1]
    assert product["sku"] == "x1" and product["price"] == 6401
    return dict(
        i=1,
        v=product["v"],
        slot=data["slots"][-1],
        nick="test visitor",
        consent=True,
        summary="private",
        key=str(uuid.uuid4()),
    )


def test_feed_auth_order_and_stale_quote(partner):
    cfg, api, user, snapshot = partner
    visit = booking(user)
    old = snapshot.model_dump()
    data = dict(old, event_id="feed2", revision=2)
    data["products"][-2]["stock"] = 0
    assert webhook(user, data, secret="wrong").status_code == 401
    assert webhook(user, data, stamp="1000000000").status_code == 401
    assert webhook(user, dict(data, tenant="other")).status_code == 403
    assert webhook(user, dict(data, currency="USD")).status_code == 422
    assert webhook(user, data).json()["result"] == "applied"
    assert webhook(user, data).json()["result"] == "duplicate"
    assert webhook(user, dict(data, revision=3)).status_code == 409
    assert webhook(user, dict(old, event_id="earlier")).json()["result"] == "ignored"
    assert user.post("/api/shop/3/visits", json=visit).status_code == 409
    assert user.get("/api/shop/3").json()["items"][1]["stock"] == 0
    with db.begin() as conn:
        query(conn, "update partner_feed set observed=1 where s=3")
    assert user.get("/api/shop/3").status_code == 503
    api.client.get("/simulate/offline")
    with pytest.raises(DeliveryError, match="upstream"):
        api.pull()


def test_delivery_loss_order_and_manual_reconciliation(partner):
    cfg, api, user, _ = partner
    data = booking(user)
    path = "/api/shop/3/visits"
    response = user.post(path, json=data).raise_for_status()
    visit = response.json()
    assert user.post(path, json=data).json() == visit
    user.patch(path + "/" + visit, json={"status": "已取消"}).raise_for_status()

    def deliver(manual=None):
        return dispatch(3, cfg, api, manual)

    def due():
        with db.begin() as conn:
            query(conn, "update visit_outbox set due=0 where s=3")

    api.client.get("/simulate/drop")
    assert deliver() == "checking"
    assert deliver() == "idle"
    due()
    assert deliver() == "done"
    api.client.get("/simulate/offline")
    for _ in range(4):
        assert deliver() == "checking"
        due()
    assert deliver() == "manual"
    assert deliver() == "idle"
    before = api.client.get("/simulate/healthy").json()
    assert len(before["posts"]) == 1
    assert "private" not in str(before) and "test visitor" not in str(before)
    pending = next(r for r in reconcile(3, cfg, api, 10) if r["state"] == "manual")
    assert pending["remote"] == "absent"
    assert deliver(pending["id"]) == "done"
    report = reconcile(3, cfg, api, 10)
    assert len(report) == 2 and all(r["remote"] == "applied" for r in report)
    assert (
        next(r for r in report if r["seq"] == 1)["request_id"] == response.headers["x-request-id"]
    )
    events = api.client.get("/simulate/healthy").json()
    assert len(events["posts"]) == 2
    assert [event["status"] for event in events["events"].values()] == ["pending", "cancelled"]


def test_concurrent_delivery_and_bad_receipt(partner):
    from concurrent.futures import ThreadPoolExecutor

    cfg, api, user, _ = partner
    user.post("/api/shop/3/visits", json=booking(user)).raise_for_status()
    api.client.get("/simulate/mismatch")
    with ThreadPoolExecutor(4) as workers:
        results = list(workers.map(lambda _: dispatch(3, cfg, api), range(4)))
    assert sorted(results) == ["idle", "idle", "idle", "manual"]
    assert len(api.client.get("/simulate/healthy").json()["posts"]) == 1
    event = reconcile(3, cfg, api, 1)[0]
    assert event["error"] == "receipt_mismatch" and event["remote"] == "applied"
    assert dispatch(3, cfg, api, event["id"]) == "done"
    assert len(api.client.get("/simulate/healthy").json()["posts"]) == 1


def test_outbox_rollback_and_local_override(partner, monkeypatch):
    from backend.visits import visit_service

    _, _, user, _ = partner
    payload = booking(user)
    original = visit_service.enqueue

    def interrupt(*args):
        original(*args)
        raise RuntimeError("simulate rollback")

    monkeypatch.setattr(visit_service, "enqueue", interrupt)
    with pytest.raises(RuntimeError, match="simulate rollback"):
        user.post("/api/shop/3/visits", json=payload)
    assert user.get("/api/mine").json() == []
    with db.connect() as conn:
        assert not query(conn, "select id from visit_outbox where s=3").first()
    user.post("/api/staff/3/login", json={"code": "1234"}).raise_for_status()
    override = {"store_id": 3, "items": [dict(i=1, stock=12, v=payload["v"])]}
    assert user.post("/api/staff/3/inventory/snapshot", json=override).status_code == 409
    monkeypatch.delenv("SMARTPICK_PARTNER_3")
    assert user.get("/api/shop/3").status_code == 503
