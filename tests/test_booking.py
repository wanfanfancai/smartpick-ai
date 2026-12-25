"""V0.5 business outcomes. All writes use the temporary database in conftest."""

import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.core.repository import db, query
from backend.main import app


class Chat:
    def __init__(self):
        self.user = TestClient(app)
        self.user.get("/api/shop/0")
        base = "/api/shop/0/chats"
        self.url = base + "/" + self.user.post(base).json()["id"]

    def history(self):
        return self.user.get(self.url).json()

    def ask(self, text, live=False):
        rev = self.history()["revision"]
        response = self.user.post(
            self.url + "/stream", json=dict(text=text, revision=rev, live=live)
        )
        frame = json.loads(response.text.strip().splitlines()[-1][6:])
        assert frame["kind"] == "done"
        return frame["data"]["results"][0]

    def card(self, action="create"):
        chat = self.history()
        return dict(
            revision=chat["revision"],
            card=chat["turns"][-1]["id"],
            action=action,
            nick="测试昵称",
            consent=True,
        )

    def submit(self, card):
        return self.user.post(self.url + "/confirm", json=card)

    def mine(self):
        return self.user.get("/api/mine").json()


@pytest.fixture
def chat():
    session = Chat()
    yield session
    with db.begin() as conn:
        query(conn, "delete from visits where owner=:o", o=session.user.cookies["visitor"])


def test_round_trip(chat):
    cards = chat.ask("预算6000，推荐两款拍照好的手机")["cards"]
    assert len(cards) == 2
    check = chat.ask("第一款明晚能约吗？")
    assert check["tool"] == "schedule" and check["slots"][0].endswith("19:00")
    confirm = chat.ask("帮我约最早的那个")
    assert confirm["tool"] == "confirm" and confirm["draft"]["i"] == cards[0]["product"]["id"]
    stale = chat.card()
    changed = chat.ask("改为后天")
    assert changed["tool"] == "draft" and chat.submit(stale).status_code == 409
    slot = changed["slots"][0]
    assert chat.ask("选时段 " + slot)["draft"]["slot"] == slot
    card = chat.card()
    assert chat.submit({**card, "consent": False}).status_code == 400
    assert chat.submit({**card, "nick": " "}).status_code == 400
    assert chat.submit({**card, "i": 2}).status_code == 422
    assert chat.mine() == []
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(chat.submit, [card, card]))
    assert responses[0].json() == responses[1].json()
    (visit,) = chat.mine()
    assert visit["slot"] == slot and visit["status"] == "待确认"
    assert "测试昵称" not in str(chat.history())
    assert chat.ask("我的预约")["visits"][0]["id"] == visit["id"]
    assert chat.ask("取消刚才的预约")["target"]["id"] == visit["id"]
    assert chat.mine()[0]["status"] == "待确认"
    cancel = chat.card("cancel")
    assert chat.submit(cancel).json() == chat.submit(cancel).json()
    assert chat.mine()[0]["status"] == "已取消"
    staff = TestClient(app)
    staff.post("/api/staff/0/login", json={"code": "1234"})
    assert any(
        v["id"] == visit["id"] and v["status"] == "已取消"
        for v in staff.get("/api/staff/0").json()["visits"]
    )


def test_ambiguity_store_discard(chat):
    chat.ask("预算6000 推荐两款")
    assert chat.ask("帮我约明晚最早的")["tool"] == "draft"
    chosen = chat.ask("第一款")["draft"]
    updated = chat.ask("换到海淀店")["draft"]
    assert updated["s"] == 1 and updated["slot"] == chosen["slot"]
    assert updated["price"] != chosen["price"]
    assert chat.ask("换成17 Pro Max")["draft"]["i"] == 4
    assert chat.ask("换回本店")["tool"] == "draft"
    chat.ask("放弃预约")
    assert not chat.mine()


def test_other_visitor_and_session(chat):
    assert chat.ask("帮我预约 iPhone 17 明晚最早的")["tool"] == "confirm"
    card = chat.card()
    other = Chat()
    assert other.user.post(chat.url + "/confirm", json=card).status_code == 404
    assert (
        chat.user.post(chat.url.replace("shop/0", "shop/1") + "/confirm", json=card).status_code
        == 404
    )
    assert chat.submit({**card, "card": "0" * 32}).status_code == 409
    assert chat.submit(card).is_success
    assert other.ask("我的预约")["visits"] == []
    assert other.ask("取消刚才的预约")["visits"] == []


def test_quote_change(chat):
    old = chat.ask("帮我约17明晚最早的")["draft"]
    with db.begin() as conn:
        query(conn, "update offers set v=v+1,base=base+20 where s=0 and i=1")
    try:
        new = chat.submit(chat.card()).json()["results"][0]
        assert new["tool"] == "confirm" and new["draft"]["price"] == old["price"] + 20
        assert not chat.mine()
        assert chat.submit(chat.card()).is_success
        assert chat.mine()[0]["price"] == old["price"] + 20
    finally:
        with db.begin() as conn:
            query(conn, "update offers set v=v-1,base=base-20 where s=0 and i=1")


def test_capacity_and_cancel_selection(chat):
    for _ in range(2):
        assert chat.ask("帮我约17明晚最早的")["tool"] == "confirm"
        assert chat.submit(chat.card()).is_success
    result = chat.ask("明晚能约吗")
    assert "暂无" in result["text"] and result["slots"]
    listing = chat.ask("取消预约")
    assert len(listing["visits"]) == 2
    target = chat.ask("第二条")["target"]
    assert target["id"] == listing["visits"][1]["id"]
    assert chat.submit(chat.card("cancel")).is_success
    assert sorted(v["status"] for v in chat.mine()) == ["已取消", "待确认"]


def test_slot_fills_before_submit(chat):
    draft = chat.ask("帮我约17明晚最早的")["draft"]
    card = chat.card()
    for _ in range(2):
        assert chat.user.post(
            "/api/shop/0/visits",
            json=dict(
                i=1,
                v=draft["v"],
                slot=draft["slot"],
                key=str(uuid.uuid4()),
                nick="占位",
                consent=True,
                summary="",
            ),
        ).is_success
    retry = chat.submit(card).json()["results"][0]
    assert retry["tool"] == "draft" and retry["slots"] and "slot" not in retry["draft"]
    assert len(chat.mine()) == 2


def test_timeout_falls_back(chat, monkeypatch):
    from backend.advisor import advisor

    def timeout(*args):
        raise httpx.ReadTimeout("simulated")

    monkeypatch.setattr(advisor, "MODEL_KEY", "test")
    monkeypatch.setattr(advisor, "plan_online", timeout)
    assert chat.ask("预算6000 推荐两款", live=True)["cards"]
    assert "模型异常" in chat.history()["turns"][0]["mode"]
    assert chat.ask("帮我约第一款明晚最早的")["tool"] == "confirm"
    assert not chat.mine()


def test_booking_scorecard(chat):
    """Fixed tasks, measured per turn. Opt in to paid model calls explicitly."""
    live = os.getenv("CHECK_ONLINE") == "1"
    if live:
        from backend.advisor.advisor import MODEL_KEY

        assert MODEL_KEY, "在线评测需要模型密钥"
    tasks = [
        [
            ("预算6000 推荐两款拍照好的手机", "recommend"),
            ("第一款明晚能约吗", "schedule"),
            ("帮我约最早的那个", "confirm"),
            ("改成后天", "draft"),
            ("最早的", "confirm"),
            ("放弃预约", "discard"),
        ],
        [
            ("帮我约17 Pro Max明晚最早的", "draft"),
            ("换到海淀店", "confirm"),
            ("放弃预约", "discard"),
        ],
        [
            ("帮我约17明天最早的", "confirm"),
            ("create", "created"),
            ("我的预约", "mine"),
            ("取消刚才的预约", "cancel"),
            ("cancel", "cancelled"),
        ],
    ]
    correct = total = completed = unexpected = duplicates = 0
    for task in tasks:
        success = True
        for message, expected in task:
            before = chat.mine()
            if message in ("create", "cancel"):
                card = chat.card(message)
                result = chat.submit(card).json()["results"][0]
                chat.submit(card).raise_for_status()
            else:
                result = chat.ask(message, live=live)
            after = chat.mine()
            if message == "create":
                duplicates += max(len(after) - len(before) - 1, 0)
                success &= len(after) == 1 and after[0]["status"] == "待确认" and after[0]["i"] == 1
            elif message == "cancel":
                success &= len(after) == 1 and after[0]["status"] == "已取消"
            else:
                unexpected += int(before != after)
                success &= before == after
            total += 1
            correct += int(result["tool"] == expected)
            success &= result["tool"] == expected
        completed += int(success)
    turns = chat.history()["turns"]
    report = dict(
        mode="online" if live else "local",
        tasks=len(tasks),
        completed=completed,
        completion=completed / len(tasks),
        steps=total,
        tool_accuracy=correct / total,
        unconfirmed_writes=unexpected,
        duplicates=duplicates,
        server_ms=sum(t["ms"] for t in turns),
        tokens=sum(t["tokens"] for t in turns),
        models=sorted({t["model"] for t in turns if t["model"]}),
    )
    print(json.dumps(report, ensure_ascii=False))
    assert completed == len(tasks) and unexpected == duplicates == 0
    if live:
        assert report["models"], "模型未调用成功，不计入在线成绩"


def test_tonight_and_edit(chat):
    chat.ask("预算6000，推荐两款拍照好的手机")
    times = chat.ask("第一款今晚能约吗？")
    assert times["tool"] == "schedule" and not times["draft"]["booking"]
    first = chat.ask("帮我约最早的那个")
    if "暂无" in times["text"]:
        assert first["tool"] == "draft" and "slot" not in first["draft"]
    else:
        assert first["draft"]["slot"] == times["slots"][0]
    tomorrow = chat.ask("改为明晚")
    assert tomorrow["slots"][0].endswith("19:00")
    assert chat.ask("第一个时段")["tool"] == "confirm"
    stale = chat.card()
    assert chat.ask("修改信息")["tool"] == "draft"
    assert chat.submit(stale).status_code == 409
    assert chat.ask("明天16:30")["draft"]["i"] == 1
    assert not chat.mine()


def test_status_rechecked_before_cancellation(chat):
    chat.ask("帮我约17明晚最早的")
    chat.submit(chat.card()).raise_for_status()
    target = chat.ask("取消刚才的预约")["target"]
    card = chat.card("cancel")
    with db.begin() as conn:
        query(conn, "update visits set status='已到店' where id=:id", id=target["id"])
    assert chat.submit(card).status_code == 409
    assert chat.mine()[0]["status"] == "已到店"
