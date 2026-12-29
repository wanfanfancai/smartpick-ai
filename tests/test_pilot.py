import json
import uuid

from fastapi.testclient import TestClient

from backend.core.access import password_hash
from backend.core.migrations import migrate
from backend.core.repository import db, query, rows
from backend.main import app, create_app

PASSWORD = "isolated_test_password"


def employee(role, scope, encoded):
    username = role + "-" + uuid.uuid4().hex[:8]
    with db.begin() as conn:
        query(
            conn,
            "insert into staff_accounts values(:u,:p,:r,:s,1)",
            u=username,
            p=encoded,
            r=role,
            s=scope,
        )
    return username


def login(client, username, sid):
    return client.post(f"/api/staff/{sid}/login", json={"username": username, "password": PASSWORD})


def ask(client, path, message, revision):
    response = client.post(
        path + "/stream", json={"text": message, "revision": revision}
    ).raise_for_status()
    return json.loads(response.text.strip().splitlines()[-1][6:])["data"]


def test_staff_scope_session_and_audit(monkeypatch):
    monkeypatch.delenv("SMARTPICK_DEMO_AUTH")
    encoded = password_hash(PASSWORD)
    clerk_id = employee("clerk", 0, encoded)
    manager_id = employee("manager", 0, encoded)
    author_id = employee("knowledge_admin", 0, encoded)
    clerk, manager, author = (TestClient(app), TestClient(app), TestClient(app))
    assert clerk.post("/api/staff/0/login", json={"code": "1234"}).status_code == 403
    assert login(clerk, clerk_id, 1).status_code == 403
    for client, user in ((clerk, clerk_id), (manager, manager_id), (author, author_id)):
        assert login(client, user, 0).json()["username"] == user
    assert clerk.get("/api/staff/1").status_code == 403
    assert clerk.get("/api/staff/0/audit").status_code == 403
    assert author.get("/api/staff/0").status_code == 403
    assert author.get("/api/staff/1/knowledge").is_success
    assert author.get("/api/staff/2/knowledge").status_code == 403
    kb = "/api/staff/0/knowledge"
    assert manager.patch(kb + "/missing", json={"published": True}).status_code == 403
    key = (
        author.post(
            kb,
            data={"title": "V08 样例"},
            files={"document": ("sample.txt", "夜间寄送服务适用须知。".encode())},
        )
        .raise_for_status()
        .json()
    )
    published = author.patch(kb + "/" + key, json={"published": True}).raise_for_status()
    try:
        audits = manager.get("/api/staff/0/audit").raise_for_status().json()
        entry = next(
            row for row in audits if row["target"] == key and row["action"] == "knowledge.publish"
        )
        assert (
            entry["username"] == author_id
            and entry["request_id"] == published.headers["X-Request-ID"]
        )
        assert "夜间寄送" not in str(entry)
    finally:
        author.patch(kb + "/" + key, json={"published": False}).raise_for_status()

    migrate()
    restarted = TestClient(create_app(), cookies=manager.cookies)
    assert restarted.get("/api/staff/0/session").raise_for_status().json()["role"] == "manager"
    restarted.post("/api/logout").raise_for_status()
    assert manager.get("/api/staff/0/session").status_code == 403


def test_lost_response_find_same_receipt_and_pilot_metrics():
    guest, outsider, manager = (TestClient(app), TestClient(app), TestClient(app))
    for client in (guest, outsider):
        client.get("/api/shop/0").raise_for_status()
    manager.post("/api/staff/0/login", json={"code": "1234"}).raise_for_status()
    base = "/api/shop/0/chats"
    path = base + "/" + guest.post(base).raise_for_status().json()["id"]
    ask(guest, path, "预算6000，推荐手机", 0)
    card = ask(guest, path, "帮我约17明晚最早的", 1)["id"]
    status_url = f"{path}/confirmation/2/{card}/create"

    def status():
        return guest.get(status_url).raise_for_status().json()

    assert status()["state"] == "pending"
    assert outsider.get(status_url).status_code == 404
    payload = dict(revision=2, card=card, action="create", nick="测试", consent=True)
    written = guest.post(path + "/confirm", json=payload)
    written.raise_for_status()
    found = status()
    assert found["state"] == "recorded"
    assert guest.post(path + "/confirm", json=payload).raise_for_status().json() == found["receipt"]
    (visit,) = guest.get("/api/mine").json()
    assert manager.patch(f"/api/shop/0/visits/{visit['id']}", json={"status": "已确认"}).is_success
    dashboard = manager.get("/api/staff/0").raise_for_status().json()
    assert dashboard["insights"]["booked"] >= 1
    cancel = ask(guest, path, "取消刚才的预约", 3)["id"]
    guest.post(
        path + "/confirm", json=dict(revision=4, card=cancel, action="cancel")
    ).raise_for_status()
    assert guest.get(f"{path}/confirmation/4/{cancel}/cancel").json()["state"] == "recorded"
    assert guest.get("/api/mine").json()[0]["status"] == "已取消"
    assert guest.get("/api/staff/0/pilot").status_code == 403
    metrics = manager.get("/api/staff/0/pilot").raise_for_status().json()
    assert set(metrics["calls"]) == {"attempted", "fallback"}
    assert set(metrics["queue"]) >= {
        "total",
        "pending",
        "retested",
        "reviewed_passed",
        "first_response_seconds",
    }
    with db.connect() as conn:
        events = rows(conn, "select action from staff_audit where target=:id", id=visit["id"])
    assert events == [{"action": "visit.已确认"}]


def test_inventory_snapshot_permissions_conflicts_and_audit():
    encoded = password_hash(PASSWORD)
    manager, clerk = TestClient(app), TestClient(app)
    for client, role in ((manager, "manager"), (clerk, "clerk")):
        login(client, employee(role, 3, encoded), 3).raise_for_status()
    endpoint = "/api/staff/3/inventory/snapshot"

    def items():
        return manager.get("/api/shop/3").raise_for_status().json()["items"][:2]

    before = items()
    batch = [dict(i=row["id"], v=row["v"], stock=row["stock"] + 1) for row in before]
    data = dict(store_id=3, items=batch)
    assert clerk.post(endpoint, json=data).status_code == 403
    assert manager.post(endpoint.replace("/3/", "/2/"), json=data).status_code == 403
    assert manager.post(endpoint, json={**data, "store_id": 2}).status_code == 409
    assert manager.post(endpoint, json={**data, "items": [batch[0], batch[0]]}).status_code == 422
    invalid = [batch[0], {**batch[1], "v": batch[1]["v"] + 1}]
    conflict = manager.post(endpoint, json={**data, "items": invalid})
    assert conflict.status_code == 409 and items() == before
    ok = manager.post(endpoint, json=data).raise_for_status()
    assert ok.json() == {"updated": 2}
    assert manager.post(endpoint, json=data).status_code == 409
    after = items()
    for old, new in zip(before, after, strict=True):
        assert new == {**old, "v": old["v"] + 1, "stock": old["stock"] + 1}
    audit = manager.get("/api/staff/3/audit").raise_for_status().json()
    assert [r["action"] for r in audit if r["request_id"] == ok.headers["X-Request-ID"]] == [
        "stock.import"
    ] * 2
    assert not any(r["request_id"] == conflict.headers["X-Request-ID"] for r in audit)
    restore = [dict(i=row["id"], v=row["v"] + 1, stock=row["stock"]) for row in before]
    manager.post(endpoint, json={**data, "items": restore}).raise_for_status()
