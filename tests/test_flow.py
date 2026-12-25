import uuid
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from backend.advisor.guide import evaluate
from backend.main import app


def test_rules():
    assert all(x["ok"] for x in evaluate())


def test_guide():
    client = TestClient(app)
    a = client.post("/api/shop/0/ask", json={"text": "预算6000，爱拍照，256G"}).json()
    assert a["cards"][0]["id"] == 1
    b = client.post("/api/shop/0/ask", json={"text": "改成4500", "prior": a["needs"]}).json()
    assert not b["cards"]


def test_booking():
    user = TestClient(app)
    staff = TestClient(app)
    p = "/api/shop/0"
    data = user.get(p).json()
    staff.get(p)
    assert staff.get("/api/staff/0").status_code == 403
    assert staff.post("/api/staff/0/login", json={"code": "1234"}).is_success
    assert staff.get("/api/staff/1").status_code == 403
    visit = {
        "nick": "访客",
        "summary": "",
        "slot": data["slots"][0],
        "key": str(uuid.uuid4()),
        "consent": True,
        "i": 1,
        "v": 1,
    }

    def add(**kwargs):
        return user.post(p + "/visits", json={**visit, **kwargs})

    assert add(consent=False).status_code == 400
    assert add(i=4).status_code == 409
    first = add().json()
    assert first == add().json()
    assert len(user.get("/api/mine").json()) == 1
    assert staff.get("/api/mine").json() == []
    path = p + "/visits/" + first
    assert user.patch(path, json={"status": "已确认"}).status_code == 403
    assert staff.patch(path, json={"status": "已完成"}).status_code == 409
    assert staff.patch(path, json={"status": "已确认"}).is_success
    assert user.get("/api/mine").json()[0]["status"] == "已确认"
    assert user.patch(path, json={"status": "已取消"}).is_success
    with ThreadPoolExecutor(4) as pool:
        codes = list(pool.map(lambda _: add(key=str(uuid.uuid4())).status_code, range(4)))
    assert sorted(codes) == [200, 200, 409, 409]
    assert staff.put(
        "/api/staff/0/offer/1", json={"base": 6300, "discount": 10, "stock": 2, "v": 1}
    ).is_success
    assert add(key=str(uuid.uuid4()), slot=data["slots"][1]).status_code == 409
