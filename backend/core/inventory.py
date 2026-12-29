"""Local offer projection shared by recommendations and transactional booking checks."""

from collections.abc import Sequence
from typing import Protocol

from sqlalchemy.engine import Connection

from backend.core.repository import catalog, query, rows, store
from backend.core.schemas import Offer


class StockLevel(Protocol):
    @property
    def i(self) -> int: ...
    @property
    def v(self) -> int: ...
    @property
    def stock(self) -> int: ...


class StaleOffer(Exception):
    """A caller tried to change a missing or superseded offer."""


def products(connection: Connection, store_id: int) -> list[dict]:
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
    return out


def lock_for_visit(conn: Connection, store_id: int, item: int) -> None:
    # Serialize store capacity first, then lock the chosen offer in the same order as imports.
    for i in sorted({0, item}):
        query(conn, "update offers set v=v where s=:s and i=:i", s=store(store_id), i=i)


def edit_offer(conn: Connection, store_id: int, item: int, offer: Offer) -> None:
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
