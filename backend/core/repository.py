import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[2]
database_url = os.getenv("DATABASE_URL")
if not database_url:
    data = ROOT / "var" / "data"
    data.mkdir(parents=True, exist_ok=True)
    database_url = "sqlite:///" + (data / "smartpick.db").as_posix()
db = create_engine(database_url, pool_pre_ping=True)
# The demo catalog contains two merchants with two stores each.
PARTNER_STORE = {0: 1, 1: 0, 2: 3, 3: 2}
stores = ["朝阳大悦城店", "海淀中关村店", "三里屯体验店", "西单体验店"]
catalog = [
    (
        "17 Pro",
        "星宇橙",
        "orange",
        256,
        8999,
        300,
        "A19 Pro",
        6.3,
        204,
        31,
        "4800 万像素三摄",
        5,
        5,
    ),
    ("17", "薰衣草紫", "purple", 256, 6199, 300, "A19", 6.3, 177, 30, "4800 万像素双摄", 4, 4),
    ("Air", "天蓝色", "blue", 256, 7499, 500, "A19 Pro", 6.5, 165, 27, "4800 万像素单摄", 2, 4),
    ("16", "群青色", "indigo", 128, 4899, 300, "A18", 6.1, 170, 22, "4800 万像素双摄", 3, 3),
    (
        "17 Pro Max",
        "深蓝色",
        "navy",
        512,
        10999,
        200,
        "A19 Pro",
        6.9,
        231,
        37,
        "4800 万像素三摄",
        5,
        5,
    ),
    ("16e", "白色", "white", 128, 3999, 200, "A18", 6.1, 167, 26, "4800 万像素单摄", 2, 2),
]


def query(connection, sql, **p):
    return connection.execute(text(sql), p)


def rows(connection, sql, **p):
    return [dict(x) for x in query(connection, sql, **p).mappings()]


def initialize():
    with db.begin() as connection:
        for ddl in [
            "chats(id text primary key,title text,revision int,s int,visitor text,updated bigint)",
            "chat_turns(chat_id text,revision int,payload text,primary key(chat_id,revision))",
            "offers(s int,i int,base int,discount int,stock int,v int,primary key(s,i))",
            "visits(id text primary key,s int,i int,owner text,slot text,status text,price int,nick text,summary text,created bigint)",
            "calls(id text primary key,s int,mode text,ms int,tokens int)",
            "consultations(id text primary key,s int,visitor text,focus text,matched int,created bigint)",
            "followups(id text primary key,visit_id text references visits(id),note text,created bigint)",
        ]:
            query(connection, "create table if not exists " + ddl)
        for store_id in range(4):
            for i, a in enumerate(catalog):
                query(
                    connection,
                    "insert into offers values(:s,:i,:b,:d,:q,1) on conflict do nothing",
                    s=store_id,
                    i=i,
                    b=a[4] + store_id * 100,
                    d=a[5],
                    q=[6, 9, 3, 5, 0, 8][(i + store_id) % 6],
                )


def products(connection, store_id):
    out = []
    for record in rows(connection, "select * from offers where s=:s order by i", s=store_id):
        i = record["i"]
        m, col, tone, gb, _, __, chip, screen, w, h, lens, cam, power = catalog[i]
        out.append(
            dict(
                **record,
                id=i,
                name="iPhone " + m,
                color=col,
                tone=tone,
                gb=gb,
                chip=chip,
                screen=screen,
                weight=w,
                hours=h,
                lens=lens,
                cam=cam,
                power=power,
                price=record["base"] - record["discount"],
            )
        )
    return out


def store(store_id):
    if store_id not in range(4):
        raise HTTPException(404, "未知门店")
    return store_id


def slots(connection, store_id):
    now = datetime.now(timezone(timedelta(hours=8)))
    used = rows(
        connection,
        "select slot,count(*) as n from visits where s=:s and status!='已取消' group by slot",
        s=store_id,
    )
    full = {record["slot"] for record in used if record["n"] >= 2}
    vals = [
        (now + timedelta(days=d)).strftime("%Y-%m-%d") + " " + h
        for d in range(4)
        for h in ["10:30", "14:00", "16:30", "19:00"]
    ]
    return [t for t in vals if t > now.strftime("%Y-%m-%d %H:%M") and t not in full]
