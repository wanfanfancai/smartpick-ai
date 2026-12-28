import json

from fastapi.testclient import TestClient

from backend.main import app

CHAT = "/api/shop/0/chats"
QUEUE = "/api/staff/0/handoffs"
KB = "/api/staff/0/knowledge"


def test_handoff_from_refusal_to_review():
    guest = TestClient(app)
    guest.get("/api/shop/0").raise_for_status()
    chat = CHAT + "/" + guest.post(CHAT).raise_for_status().json()["id"]

    def ask(question, revision):
        response = guest.post(chat + "/stream", json=dict(text=question, revision=revision))
        return json.loads(response.raise_for_status().text.strip().splitlines()[-1][6:])["data"]

    turn = ask("查资料，儿童推车寄存柜在哪里？", 0)
    assert any(r.get("needs_handoff") for r in turn["results"])
    payload = dict(revision=1, turn_id=turn["id"], consent=True)
    path = chat + "/handoff"

    staff = TestClient(app)
    staff.post("/api/staff/0/login", json={"code": "1234"}).raise_for_status()
    other = TestClient(app)
    other.get("/api/shop/0").raise_for_status()
    other.post("/api/staff/1/login", json={"code": "1234"}).raise_for_status()
    assert staff.get(QUEUE).json() == []
    assert guest.post(path, json={**payload, "consent": False}).status_code == 422
    assert other.post(path, json=payload).status_code == 404
    assert guest.post(path.replace("/shop/0/", "/shop/1/"), json=payload).status_code == 404
    assert guest.post(path, json={**payload, "turn_id": "0" * 32}).status_code == 409
    receipt = guest.post(path, json=payload).raise_for_status().json()
    assert guest.post(path, json=payload).raise_for_status().json() == receipt
    assert guest.get(chat).json()["handoffs"] == [receipt["id"]]
    assert guest.get(QUEUE).status_code == 403
    assert other.get(QUEUE).status_code == 403
    assert other.get(QUEUE.replace("/0/", "/1/")).json() == []
    (row,) = staff.get(QUEUE).raise_for_status().json()
    assert row["question"] == turn["question"]
    assert staff.get("/api/staff/0/pilot").json()["queue"]["pending"] == 1
    task = QUEUE + "/" + row["id"]
    assert (
        other.post(task.replace("/0/", "/1/") + "/retest", json={"revision": 0}).status_code == 404
    )
    assert staff.post(task + "/retest", json={"revision": 0}).status_code == 409
    classification = dict(reason="missing", note="添加寄存须知", revision=0)
    staff.patch(task, json=classification).raise_for_status()
    assert staff.patch(task, json=classification).status_code == 409
    staff.post(task + "/retest", json={"revision": 1}).raise_for_status()
    row = staff.get(QUEUE).json()[0]
    assert not row["checked"]["citation"]
    assert (
        staff.post(task + "/review", json=dict(relevant=True, revision=row["revision"])).status_code
        == 409
    )

    doc = (
        staff.post(
            KB,
            data=dict(title="儿童推车寄存"),
            files={"document": ("rule.txt", "儿童推车寄存柜在服务台旁，寄存免费。".encode())},
        )
        .raise_for_status()
        .json()
    )
    try:
        staff.patch(KB + "/" + doc, json=dict(published=True)).raise_for_status()
        staff.post(task + "/retest", json={"revision": row["revision"]}).raise_for_status()
        row = staff.get(QUEUE).json()[0]
        assert row["checked"]["citation"]["doc"] == doc
        assert "免费" in row["checked"]["answer"]
        staff.post(
            task + "/review", json=dict(relevant=True, revision=row["revision"])
        ).raise_for_status()
        assert staff.get(QUEUE).json()[0]["review"] == "accepted"
        queue = staff.get("/api/staff/0/pilot").json()["queue"]
        assert queue["pending"] == 0
        assert queue["reviewed_passed"] == queue["retested"] == 1
        assert queue["first_response_seconds"] >= 0
        answered = ask(turn["question"], 1)
        assert any(
            r.get("citation", {}).get("doc") == doc
            for r in answered["results"]
            if r.get("citation")
        )
        assert (
            guest.post(path, json={**payload, "revision": 2, "turn_id": answered["id"]}).status_code
            == 409
        )
    finally:
        staff.patch(KB + "/" + doc, json=dict(published=False)).raise_for_status()
