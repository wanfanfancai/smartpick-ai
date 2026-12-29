import json
import time
import uuid

from backend.advisor import workflow
from backend.core.repository import db, query, rows, store
from backend.core.runtime import budget
from backend.knowledge.handoffs import submitted


class ChatNotFound(Exception):
    """The requested chat or turn is outside the visitor's visible history."""


def scope(store_id: int, who: str) -> dict:
    return dict(s=store(store_id), visitor=who)


def history(store_id: int, who: str):
    with db.connect() as conn:
        return rows(
            conn,
            "select id,title,revision from chats where s=:s and visitor=:visitor order by updated desc",
            **scope(store_id, who),
        )


def create(store_id: int, who: str):
    chat = dict(id=uuid.uuid4().hex, title="新对话", revision=0)
    with db.begin() as conn:
        query(
            conn,
            "insert into chats(id,title,revision,s,visitor,updated) values(:id,:title,:revision,:s,:visitor,:updated)",
            **chat,
            **scope(store_id, who),
            updated=time.time_ns(),
        )
    return chat


def read(store_id: int, chat_id: str, who: str):
    with db.connect() as conn:
        chat = rows(
            conn,
            "select id,title,revision from chats where id=:id and s=:s and visitor=:visitor",
            id=chat_id,
            **scope(store_id, who),
        )
        if not chat:
            raise ChatNotFound("未找到本店会话")
        turns = rows(
            conn, "select payload from chat_turns where chat_id=:id order by revision", id=chat_id
        )
        pending = workflow.load(conn, chat_id, store_id, who, chat[0]["revision"])
        return {
            "pending_task": bool(pending),
            **chat[0],
            "turns": [json.loads(row["payload"]) for row in turns],
            "handoffs": submitted(conn, store_id, chat_id),
        }


def delete(store_id: int, chat_id: str, who: str):
    with db.begin() as conn:
        if not query(
            conn,
            "delete from chats where id=:id and s=:s and visitor=:visitor",
            id=chat_id,
            **scope(store_id, who),
        ).rowcount:
            raise ChatNotFound("未找到本店会话")
        purge_chat(conn, chat_id)
    return True


def purge_chat(conn, chat_id: str) -> None:
    """Remove chat-owned records under the caller's chat lock."""
    workflow.clear(conn, chat_id)
    query(conn, "delete from knowledge_handoffs where chat_id=:id", id=chat_id)
    turns = rows(conn, "select payload from chat_turns where chat_id=:id", id=chat_id)
    for row in turns:
        key = json.loads(row["payload"])["id"]
        query(conn, "delete from consultations where id=:id", id=key)
        query(conn, "delete from calls where id=:id", id=key)
    query(conn, "delete from chat_turns where chat_id=:id", id=chat_id)


def commit(chat: dict, turn: dict, store_id: int, who: str) -> bool:
    limit = budget()
    with limit.lock:
        if limit.cancelled.is_set():
            return False
        with db.begin() as conn:
            return append_turn(conn, chat, turn, store_id, who)


def append_turn(conn, chat: dict, turn: dict, store_id: int, who: str) -> bool:
    new_revision = chat["revision"] + 1
    changed = query(
        conn,
        """update chats set revision=revision+1,updated=:now,
        title=case when revision=0 then :title else title end
        where id=:id and s=:s and visitor=:visitor and revision=:revision""",
        now=time.time_ns(),
        title=turn["question"][:22],
        id=chat["id"],
        s=store_id,
        visitor=who,
        revision=chat["revision"],
    )
    if not changed.rowcount:
        return False
    if turn["mode"] == "预约服务" or chat.get("pending_task"):
        workflow.advance(conn, chat, store_id, who, turn)
    query(
        conn,
        "insert into chat_turns(chat_id,revision,payload) values(:id,:revision,:payload)",
        id=chat["id"],
        revision=new_revision,
        payload=json.dumps(turn, ensure_ascii=False),
    )
    if turn["mode"] == "预约服务":
        return True
    common = dict(id=turn["id"], s=store_id)
    query(
        conn,
        "insert into calls values(:id,:s,:mode,:ms,:tokens)",
        **common,
        mode=turn["mode"],
        ms=turn["ms"],
        tokens=turn["tokens"],
    )
    selections = [r for r in turn["results"] if r["tool"] in {"recommend", "nearby", "compare"}]
    if not selections:
        return True
    query(
        conn,
        "insert into consultations values(:id,:s,:visitor,:focus,:matched,:created)",
        **common,
        visitor=who,
        focus=turn["needs"].get("focus", "综合"),
        matched=int(any(card["product"]["stock"] for r in selections for card in r["cards"])),
        created=int(time.time()),
    )
    return True


def lock_chat(conn, store_id: int, who: str, chat_id: str) -> None:
    if not query(
        conn,
        "update chats set updated=updated where id=:id and s=:s and visitor=:visitor",
        id=chat_id,
        **scope(store_id, who),
    ).rowcount:
        raise ChatNotFound("未找到本店会话")


def handoff_turn(conn, store_id: int, who: str, chat_id: str, revision: int) -> dict:
    matches = rows(
        conn,
        """select t.payload from chat_turns t join chats c on c.id=t.chat_id
            where c.id=:id and c.s=:s and c.visitor=:visitor and t.revision=:revision""",
        id=chat_id,
        revision=revision,
        **scope(store_id, who),
    )
    if not matches:
        raise ChatNotFound("未找到本店对话轮次")
    return json.loads(matches[0]["payload"])


def receipt_records(store_id: int, who: str, chat_id: str, revision: int) -> list[dict]:
    with db.connect() as conn:
        records = rows(
            conn,
            """select c.revision as current_revision,t.revision,t.payload
            from chats c left join chat_turns t
            on t.chat_id=c.id and (t.revision=:r or t.revision=:next)
            where c.id=:id and c.s=:s and c.visitor=:visitor order by t.revision""",
            r=revision,
            next=revision + 1,
            id=chat_id,
            **scope(store_id, who),
        )
    if not records:
        raise ChatNotFound("未找到本店会话")
    return records


def confirmation_turns(conn, chat_id: str, revision: int) -> list[dict]:
    records = rows(
        conn,
        "select payload from chat_turns where chat_id=:id and revision>=:r order by revision limit 2",
        id=chat_id,
        r=revision,
    )
    return [json.loads(row["payload"]) for row in records]
