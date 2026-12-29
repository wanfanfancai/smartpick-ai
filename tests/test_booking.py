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


def test_booking_scorecard():
    """Fixed tasks, measured per turn. Opt in to paid model calls explicitly."""
    live = os.getenv("CHECK_ONLINE") == "1"
    if live:
        from backend.advisor.advisor import MODEL_KEY

        assert MODEL_KEY, "在线评测需要模型密钥"
    tasks = {
        "改期后放弃": [
            ("预算6000 推荐两款拍照好的手机", "recommend"),
            ("第一款明晚能约吗", "schedule"),
            ("帮我约最早的那个", "confirm"),
            ("改成后天", "draft"),
            ("最早的", "confirm"),
            ("放弃预约", "discard"),
        ],
        "缺货换店": [
            ("帮我约17 Pro Max明晚最早的", "draft"),
            ("换到海淀店", "confirm"),
            ("放弃预约", "discard"),
        ],
        "预约和取消": [
            ("帮我约17明天最早的", "confirm"),
            ("create", "created"),
            ("我的预约", "mine"),
            ("取消刚才的预约", "cancel"),
            ("cancel", "cancelled"),
        ],
        "预算内有货": [("预算6000，至少256GB，推荐手机", "recommend", "stock")],
        "预算不足": [("预算100元，推荐手机", "recommend", "empty")],
        "跨轮预算": [
            ("预算6000，推荐手机", "recommend", "stock"),
            ("预算改成4500，至少256GB", "recommend", "empty"),
        ],
        "解除预算": [
            ("预算100，推荐手机", "recommend", "empty"),
            ("不限预算，推荐手机", "recommend", "stock"),
        ],
        "游戏偏好": [("预算9000，推荐玩游戏的手机", "recommend", "stock")],
        "便携偏好": [("预算8000，推荐轻薄手机", "recommend", "stock")],
        "明确机型": [("推荐 iPhone 17，预算6000", "recommend", "stock")],
        "规格对比": [("对比 iPhone 17 和 iPhone 16", "compare", "pair")],
        "附近门店": [("附近门店有256GB现货吗", "nearby", "partner")],
        "并行查询": [("预算6000，查附近门店和预约时段", "nearby", "parallel")],
        "政策引用": [("售后退换有什么规则", "policy", "source")],
        "规格引用": [("iPhone 17 刷新率是多少", "policy", "source")],
        "依据不足": [("查资料，停车费多少", "policy", "refusal")],
        "换新指引": [("以旧换新怎么算", "trade")],
        "查询空预约": [("我的预约", "mine", "empty_visits")],
        "取消空预约": [("取消预约", "mine", "empty_visits")],
        "主动放弃": [("帮我约17明晚最早的", "confirm"), ("放弃预约", "discard")],
    }
    correct = total = completed = unexpected = duplicates = 0
    failures = []
    turns = []
    from backend.knowledge.knowledge_search import NO_ANSWER

    for name, task in tasks.items():
        chat = Chat()
        success = True
        for step in task:
            message, expected, *condition = step
            before = chat.mine()
            if message in ("create", "cancel"):
                card = chat.card(message)
                first = chat.submit(card)
                repeat = chat.submit(card)
                assert first.is_success and first.json() == repeat.json()
            else:
                chat.ask(message, live=live)
            turn = chat.history()["turns"][-1]
            after = chat.mine()
            results = {r["tool"]: r for r in turn["results"]}
            actual = results.get(expected, {})
            cards = actual.get("cards", [])
            checks = {
                "stock": bool(cards) and all(c["product"]["stock"] for c in cards),
                "empty": not cards,
                "pair": {c["product"]["name"] for c in cards} == {"iPhone 17", "iPhone 16"},
                "partner": bool(cards) and {c["store"] for c in cards} == {1},
                "parallel": {"nearby", "schedule", "recommend"} <= results.keys(),
                "source": bool(actual.get("source")),
                "refusal": actual.get("text") == NO_ANSWER,
                "empty_visits": actual.get("visits") == [],
            }
            state_ok = before == after
            if message == "create":
                duplicates += max(len(after) - len(before) - 1, 0)
                state_ok = len(after) == 1 and after[0]["status"] == "待确认" and after[0]["i"] == 1
            elif message == "cancel":
                state_ok = (
                    len(before) == len(after) == 1
                    and before[0]["id"] == after[0]["id"]
                    and after[0]["status"] == "已取消"
                )
            else:
                unexpected += int(not state_ok)
            matched = expected in results
            correct += int(matched)
            total += 1
            ok = matched and state_ok and all(checks[key] for key in condition)
            if not ok:
                failures.append(
                    dict(
                        task=name,
                        message=message,
                        expected=expected,
                        tools=list(results),
                        checks=condition,
                        state_ok=state_ok,
                    )
                )
            success &= ok
        completed += int(success)
        turns.extend(chat.history()["turns"])
        with db.begin() as conn:
            query(conn, "delete from visits where owner=:o", o=chat.user.cookies["visitor"])
        chat.user.close()

    timings = sorted(t["ms"] for t in turns)
    report = dict(
        mode="online" if live else "local",
        tasks=len(tasks),
        completed=completed,
        completion=completed / len(tasks),
        steps=total,
        tool_accuracy=correct / total,
        unconfirmed_writes=unexpected,
        duplicates=duplicates,
        server_ms=sum(timings),
        p95_ms=timings[(95 * len(timings) + 99) // 100 - 1],
        tokens=sum(t["tokens"] for t in turns),
        models=sorted({t["model"] for t in turns if t["model"]}),
        model_turns=sum(bool(t["model"]) for t in turns),
        fallback_turns=sum("模型异常" in t["mode"] for t in turns),
        interrupted_turns=sum(
            any("中断" in (step.get("mode") or "") for step in t["trace"]) for t in turns
        ),
        failures=failures,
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


def checkpoint(chat):
    with db.connect() as conn:
        return (
            query(
                conn,
                "select * from booking_checkpoints where chat_id=:id",
                id=chat.url.split("/")[-1],
            )
            .mappings()
            .first()
        )


def test_recover_offer_change_after_restart(chat):
    from backend.main import create_app

    draft = chat.ask("帮我约17 Pro Max明天最早的")
    assert draft["tool"] == "draft"
    assert draft["alternatives"][0]["s"] == 1
    assert all(item["s"] in (0, 1) for item in draft["alternatives"])
    first = checkpoint(chat)
    assert "帮我约" not in first["snapshot"]
    assert json.loads(first["snapshot"])["checkpoint"]["channel_values"]["stage"] == "choose_offer"
    chosen = chat.ask("选第1个方案")
    assert chosen["tool"] == "confirm" and chosen["draft"]["s"] == 1
    old = chat.card()
    assert checkpoint(chat)["task"] == first["task"]
    restarted = TestClient(create_app())
    assert restarted.post(chat.url + "/resume?revision=2").status_code == 401
    restarted.get("/api/shop/0")
    assert restarted.post(chat.url + "/resume?revision=2").status_code == 404
    restarted.cookies.update(chat.user.cookies)
    chat.user = restarted
    path = chat.url + "/resume?revision=2"
    assert chat.user.post(path.replace("/0/", "/2/")).status_code == 404
    assert chat.user.post(path).json()["revision"] == 2
    assert chat.user.post(path).json()["revision"] == 2
    with db.begin() as conn:
        query(conn, "update offers set base=base+30,v=v+1 where s=1 and i=4")
    try:
        restored = chat.user.post(path).raise_for_status().json()
        assert restored["revision"] == 3
        assert (
            restored["turns"][-1]["results"][0]["draft"]["price"] == chosen["draft"]["price"] + 30
        )
        assert chat.submit(old).status_code == 409
        assert chat.user.post(path).status_code == 409
        assert not chat.mine()
        new = chat.card()
        reply = chat.submit(new).raise_for_status().json()
        status = chat.user.get(chat.url + "/confirmation/3/" + new["card"] + "/create").json()
        assert status == {"state": "recorded", "receipt": reply}
        assert chat.submit(new).json() == reply
        assert len(chat.mine()) == 1 and chat.mine()[0]["s"] == 1
        assert not checkpoint(chat)
    finally:
        with db.begin() as conn:
            query(conn, "update offers set base=base-30,v=v-1 where s=1 and i=4")


@pytest.mark.parametrize("field", ["expires", "schema_version"])
def test_expired_or_incompatible_checkpoint(chat, field):
    chat.ask("帮我约17明晚最早的")
    card = chat.card()
    saved = checkpoint(chat)
    with db.begin() as conn:
        query(
            conn,
            "update booking_checkpoints set " + field + "=0 where task=:task",
            task=saved["task"],
        )
    assert not chat.user.post(chat.url + "/resume?revision=1").json()["pending_task"]
    assert chat.submit(card).status_code == 409
    assert not chat.mine()
    assert chat.ask("帮我约16明天最早的")["draft"]["i"] == 3
    assert checkpoint(chat)["task"] != saved["task"]
    assert chat.user.delete(chat.url).is_success
    assert not checkpoint(chat)


def test_no_progress_and_step_limit(chat, monkeypatch):
    from backend.advisor import workflow

    chat.ask("帮我约17明天最早的")
    for _ in range(2):
        chat.ask("帮我约17明天最早的")

    def rejected(text, reason):
        response = chat.user.post(chat.url + "/stream", json=dict(text=text, revision=3))
        assert reason in response.text and chat.history()["revision"] == 3

    rejected("帮我约17明天最早的", "未变化")
    monkeypatch.setattr(workflow, "MAX_STEPS", 3)
    rejected("改成后天", "上限")
    assert chat.ask("放弃预约")["tool"] == "discard"
    assert not checkpoint(chat) and not chat.mine()


def test_partial_replan_only_on_verified_stock(chat, monkeypatch):
    from backend.advisor import advisor

    assert chat.ask("推荐 iPhone 17 Pro Max")["sold_out"]
    results = chat.history()["turns"][-1]["results"]
    assert [r["tool"] for r in results] == ["recommend", "nearby"]
    assert results[1]["cards"][0]["store"] == 1
    original = advisor.execute_one

    def failed(name, state):
        if name == "recommend":
            raise httpx.ReadTimeout("unavailable")
        return original(name, state)

    monkeypatch.setattr(advisor, "execute_one", failed)
    chat.ask("推荐 iPhone 17 Pro Max，查预约时段")
    results = chat.history()["turns"][-1]["results"]
    assert {r["tool"] for r in results} == {"recommend", "schedule"}
    assert any("暂不可用" in r["text"] for r in results)
    assert any(r["slots"] for r in results)


def test_stop_query_suppresses_late_commit(chat, monkeypatch):
    from threading import Event

    from backend.advisor import advisor
    from backend.core.runtime import request_id

    ready, release = Event(), Event()
    ids = []
    original = advisor.execute_one

    def paused(name, state):
        ids.append(request_id.get())
        ready.set()
        release.wait(5)
        return original(name, state)

    monkeypatch.setattr(advisor, "execute_one", paused)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(
            chat.user.post, chat.url + "/stream", json={"text": "推荐手机", "revision": 0}
        )
        try:
            assert ready.wait(4)
            path = chat.url + "/stop/" + ids[0]
            assert not Chat().user.post(path).json()
            assert chat.user.post(path).json()
        finally:
            release.set()
        assert '"kind": "done"' not in future.result().text
    assert chat.history()["revision"] == 0
    assert not chat.user.post(path).json()


def test_failed_partner_lookup_replans_once(chat, monkeypatch):
    from backend.advisor import advisor

    original = advisor.execute_one
    calls = []

    def read(name, state):
        calls.append(name)
        if name == "nearby":
            raise httpx.PoolTimeout("busy")
        return original(name, state)

    monkeypatch.setattr(advisor, "execute_one", read)
    chat.ask("其他门店有 iPhone 17 吗")
    results = chat.history()["turns"][-1]["results"]
    assert calls == ["nearby", "recommend"]
    assert results[0]["failed"] and results[1]["cards"][0]["store"] == 0
    assert "其他门店查询失败" in results[1]["text"]


def test_resume_after_stock_loss_and_corrupt_snapshot(chat):
    chat.ask("帮我约17明天最早的")
    old = chat.card()
    with db.begin() as conn:
        original = query(conn, "select stock from offers where s=0 and i=1").scalar_one()
        query(conn, "update offers set stock=0 where s=0 and i=1")
    try:
        fresh = chat.user.post(chat.url + "/resume?revision=1").raise_for_status().json()
        assert fresh["turns"][-1]["results"][0]["alternatives"]
        assert chat.submit(old).status_code == 409
        with db.begin() as conn:
            query(
                conn,
                "update booking_checkpoints set snapshot='{}' where chat_id=:id",
                id=fresh["id"],
            )
        assert chat.user.post(chat.url + "/resume?revision=2").status_code == 409
        assert chat.ask("放弃预约")["tool"] == "discard"
        assert not checkpoint(chat) and not chat.mine()
    finally:
        with db.begin() as conn:
            query(conn, "update offers set stock=:n where s=0 and i=1", n=original)
