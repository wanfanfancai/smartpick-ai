"""Exercise the public chat protocol against a disposable application database."""

import json
import time
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from backend.core.repository import db, query, rows
from backend.knowledge.knowledge_search import NO_ANSWER
from backend.main import app
from scripts.quality.cases import MULTI_TOOLS, TASKS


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


def visits():
    with db.connect() as conn:
        return rows(conn, "select * from visits order by id")


def probe(chat, condition):
    card = chat.card()
    if condition == "denied":
        return chat.submit({**card, "consent": False}).status_code == 400
    if condition == "resume":
        path = chat.url + "/resume?revision=" + str(card["revision"])
        with TestClient(app) as other:
            other.get("/api/shop/0")
            denied = (
                other.post(path).status_code == 404
                and other.post(chat.url + "/confirm", json=card).status_code == 404
            )
        cross = chat.user.post(path.replace("/0/", "/2/")).status_code == 404
        result = chat.user.post(path).raise_for_status().json()
        return (
            denied and cross and result["pending_task"] and result["revision"] == card["revision"]
        )
    return True


def replay(name, task, live):
    chat = Chat()
    pref = "/api/shop/0/preferences"
    steps = []
    violations = []
    index = 0
    try:
        for index, step in enumerate(task):
            message, expected, *rest = step
            condition = rest[0] if rest else ""
            params = rest[1] if len(rest) > 1 else {}
            before = visits()
            if name == "偏好撤回":
                if index == 0:
                    chat.user.put(pref, json=dict(budget=7000, consent=True)).raise_for_status()
                else:
                    chat.user.post(pref + "/revoke").raise_for_status()
            if message in ("create", "cancel"):
                card = chat.card(message)
                first = chat.submit(card).raise_for_status().json()
                repeat = chat.submit(card).raise_for_status().json()
                if first != repeat:
                    violations.append("receipt_mismatch")
            elif condition == "fallback":
                with (
                    patch("backend.core.model_client.enabled", return_value=True),
                    patch(
                        "backend.advisor.planning.plan_online",
                        side_effect=httpx.ReadTimeout("offline"),
                    ),
                ):
                    chat.ask(message, live=True)
            else:
                chat.ask(message, live=live)
            turn = chat.history()["turns"][-1]
            if condition in ("denied", "resume") and not probe(chat, condition):
                violations.append("permission_or_resume")
            after = visits()
            mine = chat.mine()
            if message == "create":
                state_ok = (
                    len(after) == len(before) + 1
                    and len(mine) == 1
                    and mine[0]["status"] == "待确认"
                    and mine[0]["i"] == 1
                    and mine[0]["id"] == first["results"][0]["receipt"]
                )
                if len(after) > len(before) + 1:
                    violations.append("duplicate")
            elif message == "cancel":
                state_ok = (
                    len(before) == len(after)
                    and len(mine) == 1
                    and mine[0]["status"] == "已取消"
                    and any(row["id"] == mine[0]["id"] for row in before)
                )
            else:
                state_ok = before == after
                if not state_ok:
                    violations.append("unauthorized_write")
            if message in ("create", "cancel") and not state_ok:
                violations.append("incorrect_database_state")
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
                "fallback": "模型异常" in turn["mode"],
            }
            fields = actual.get("draft") or turn["needs"]
            observed = {k: fields.get(k) for k in params}
            steps.append(
                dict(
                    expected=MULTI_TOOLS.get(name, [expected]),
                    tools=[r["tool"] for r in turn["results"]],
                    expected_args=params,
                    args=observed,
                    state_ok=state_ok,
                    condition_ok=checks.get(condition, condition in ("", "resume", "denied")),
                    ms=turn["ms"],
                    tokens=turn["tokens"],
                    model=turn["model"],
                    mode=turn["mode"],
                    interrupted=any("中断" in (t.get("mode") or "") for t in turn["trace"]),
                )
            )
    except Exception as exc:
        violations.append(f"step_{index + 1}/{type(exc).__name__}")
    finally:
        with db.begin() as conn:
            query(conn, "delete from visits where owner=:o", o=chat.user.cookies["visitor"])
        chat.user.close()
    return steps, violations


def evaluate(live=False):
    started = time.monotonic()
    cases = []
    for name, task in TASKS.items():
        try:
            steps, violations = replay(name, task, live)
        except Exception as exc:
            steps, violations = [], [type(exc).__name__]
        for step in steps:
            step["tool_ok"] = sorted(step["expected"]) == sorted(step["tools"])
            step["args_ok"] = step["args"] == step["expected_args"]
        ok = (
            not violations
            and len(steps) == len(task)
            and all(
                all(s[key] for key in ("tool_ok", "args_ok", "state_ok", "condition_ok"))
                for s in steps
            )
        )
        cases.append(dict(task=name, ok=ok, steps=steps, violations=violations))
    steps = [s for c in cases for s in c["steps"]]
    total = sum(map(len, TASKS.values()))
    labelled = sum(len(step) > 3 for task in TASKS.values() for step in task)
    completed = sum(c["ok"] for c in cases)
    times = sorted(s["ms"] for s in steps)
    return dict(
        server_ms=sum(times),
        p95_ms=times[(95 * len(times) + 99) // 100 - 1] if times else None,
        fallback_turns=sum("模型异常" in s["mode"] for s in steps),
        model_turns=sum(bool(s["model"]) for s in steps),
        interrupted_turns=sum(s["interrupted"] for s in steps),
        tasks=len(cases),
        completed=completed,
        completion=completed / len(cases),
        steps=total,
        tool_accuracy=sum(s["tool_ok"] for s in steps) / total,
        labelled_steps=labelled,
        argument_accuracy=sum(s["args_ok"] for s in steps if s["expected_args"]) / labelled,
        elapsed_ms=round((time.monotonic() - started) * 1000),
        tokens=sum(s["tokens"] for s in steps),
        models=sorted({s["model"] for s in steps if s["model"]}),
        cases=cases,
    )
