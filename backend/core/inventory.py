"""Local offer projection shared by recommendations and transactional booking checks."""

import hashlib
import time
from collections.abc import Sequence
from typing import Protocol

from fastapi import HTTPException
from sqlalchemy.engine import Connection

from backend.core.partner import Partner, Snapshot, configured
from backend.core.repository import catalog, query, rows, store
from backend.core.runtime import request_id
from backend.core.schemas import Offer


class StockLevel(Protocol):
    @property
    def i(self) -> int: ...
    @property
    def v(self) -> int: ...
    @property
    def stock(self) -> int: ...


class FeedUnavailable(HTTPException):
    def __init__(self):
        super().__init__(503, "门店库存或报价待核验，请稍后重试")


class StaleOffer(Exception):
    """A caller tried to change a missing or superseded offer."""


def products(connection: Connection, store_id: int) -> list[dict]:
    cfg = configured(store_id)
    feed = (
        query(connection, "select * from partner_feed where s=:s", s=store(store_id))
        .mappings()
        .first()
    )
    if cfg or feed:
        if (
            not cfg
            or not feed
            or feed["binding"] != cfg.binding
            or time.time() - feed["observed"] > cfg.ttl
        ):
            raise FeedUnavailable()
    out = []
    for record in rows(connection, "select * from offers where s=:s order by i", s=store(store_id)):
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
    if cfg:
        for item in out:
            item.update(source="partner", observed=feed["observed"], sku=cfg.skus[item["id"]])
    return out


def lock_for_visit(conn: Connection, store_id: int, item: int) -> None:
    # Serialize store capacity first, then lock the chosen offer in the same order as imports.
    for i in sorted({0, item}):
        query(conn, "update offers set v=v where s=:s and i=:i", s=store(store_id), i=i)


def edit_offer(conn: Connection, store_id: int, item: int, offer: Offer) -> None:
    require_local(conn, store_id)
    if not query(
        conn,
        "update offers set base=:base,discount=:discount,stock=:stock,v=v+1 where i=:i and s=:s and v=:v",
        s=store(store_id),
        i=item,
        **offer.model_dump(),
    ).rowcount:
        raise StaleOffer


def apply_stock(conn: Connection, store_id: int, levels: Sequence[StockLevel]) -> None:
    """Apply absolute quantities in the caller's transaction. A conflict aborts the batch."""
    require_local(conn, store_id)
    if not levels or len({level.i for level in levels}) != len(levels):
        raise ValueError("invalid stock batch")
    for level in sorted(levels, key=lambda row: row.i):
        if not query(
            conn,
            "update offers set stock=:stock,v=v+1 where s=:s and i=:i and v=:v",
            s=store(store_id),
            i=level.i,
            v=level.v,
            stock=level.stock,
        ).rowcount:
            raise StaleOffer


def require_local(conn: Connection, sid: int) -> None:
    if configured(sid) or query(conn, "select 1 from partner_feed where s=:s", s=sid).first():
        raise HTTPException(409, "此门店的报价与库存由外部系统维护")


def apply_feed(conn: Connection, sid: int, cfg: Partner, snapshot: Snapshot) -> str:
    snapshot.validate_for(cfg)
    digest = hashlib.sha256(snapshot.model_dump_json().encode()).hexdigest()
    # Serialize snapshots and bookings on the same store row.
    lock_for_visit(conn, sid, 0)
    old = query(conn, "select * from partner_feed where s=:s", s=sid).mappings().first()
    if old and old["binding"] != cfg.binding:
        raise StaleOffer("binding changed")
    prior = query(
        conn,
        "select fingerprint from partner_events where s=:s and event_id=:id",
        s=sid,
        id=snapshot.event_id,
    ).scalar()
    if prior:
        if prior != digest:
            raise StaleOffer("event collision")
        return "duplicate"
    if old and snapshot.revision <= old["revision"]:
        if snapshot.revision == old["revision"]:
            raise StaleOffer("revision collision")
        return "ignored"
    if not -30 <= time.time() - snapshot.observed <= cfg.ttl or (
        old and snapshot.observed < old["observed"]
    ):
        raise StaleOffer("stale snapshot")
    by_sku = {p.sku: p for p in snapshot.products}
    for i, sku in enumerate(cfg.skus):
        p = by_sku[sku]
        if not query(
            conn,
            """update offers set
            v=v+case when :first=1 or base<>:base or discount<>:discount or stock<>:stock then 1 else 0 end,
            base=:base,discount=:discount,stock=:stock where s=:s and i=:i""",
            first=int(not old),
            s=sid,
            i=i,
            base=p.base_fen // 100,
            discount=p.discount_fen // 100,
            stock=p.stock,
        ).rowcount:
            raise StaleOffer("missing item")
    query(
        conn,
        """insert into partner_feed(s,binding,revision,observed,event_id)
        values(:s,:b,:r,:t,:id) on conflict(s) do update set revision=:r,observed=:t,event_id=:id""",
        s=sid,
        b=cfg.binding,
        r=snapshot.revision,
        t=snapshot.observed,
        id=snapshot.event_id,
    )
    query(
        conn,
        "insert into partner_events values(:s,:id,:hash,:rid)",
        s=sid,
        id=snapshot.event_id,
        hash=digest,
        rid=request_id.get(),
    )
    return "applied"
