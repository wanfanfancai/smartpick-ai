import hmac
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.concurrency import run_in_threadpool

from backend.core import inventory
from backend.core.access import audit, staff
from backend.core.partner import Snapshot, configured
from backend.core.repository import catalog, db
from backend.core.schemas import Offer

router = APIRouter()


@router.put("/api/staff/{store_id}/offer/{i}")
def edit(store_id: int, i: int, payload: Offer, request: Request):
    actor = staff(request, store_id, "offers")
    if payload.discount >= payload.base:
        raise HTTPException(400, "优惠必须低于原价")
    with db.begin() as connection:
        try:
            inventory.edit_offer(connection, store_id, i, payload)
        except inventory.StaleOffer:
            raise HTTPException(409, "数据已变化，请刷新") from None
        audit(connection, request, actor, store_id, "offer.update", str(i))
    return True


class StockItem(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    i: int = Field(ge=0, lt=len(catalog))
    stock: int = Field(ge=0, le=9999)
    v: int = Field(ge=1, lt=2**31 - 1)


class StockSnapshot(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    store_id: int
    items: list[StockItem] = Field(min_length=1, max_length=len(catalog))

    @model_validator(mode="after")
    def unique_items(self):
        if len({row.i for row in self.items}) != len(self.items):
            raise ValueError("duplicate item")
        return self


@router.post("/api/staff/{store_id}/inventory/snapshot")
def import_stock(store_id: int, payload: StockSnapshot, request: Request) -> dict[str, int]:
    actor = staff(request, store_id, "offers")
    if payload.store_id != store_id:
        raise HTTPException(409, "库存快照与门店不匹配")
    try:
        with db.begin() as conn:
            inventory.apply_stock(conn, store_id, payload.items)
            for row in payload.items:
                audit(conn, request, actor, store_id, "stock.import", str(row.i))
    except inventory.StaleOffer:
        raise HTTPException(409, "库存版本已变化，请重新核对整批数据") from None
    return {"updated": len(payload.items)}


@router.post("/api/partner/{store_id}/offers")
async def receive_offers(store_id: int, request: Request) -> dict[str, str]:
    cfg = configured(store_id)
    if not cfg:
        raise HTTPException(404, "未配置此门店")
    stamp = request.headers.get("x-timestamp", "")
    signature = request.headers.get("x-signature", "")
    raw = await request.body()
    if not (
        stamp.isascii()
        and stamp.isdecimal()
        and len(stamp) == 10
        and abs(time.time() - int(stamp)) <= 300
    ):
        raise HTTPException(401, "回调已过期")
    expected = hmac.digest(
        cfg.secret.get_secret_value().encode(), f"{stamp}.{store_id}.".encode() + raw, "sha256"
    ).hex()
    if not signature.isascii() or not hmac.compare_digest(expected, signature):
        raise HTTPException(401, "回调签名错误")

    def apply():
        try:
            snapshot = Snapshot.model_validate_json(raw)
            with db.begin() as conn:
                return inventory.apply_feed(conn, store_id, cfg, snapshot)
        except PermissionError:
            raise HTTPException(403, "门店范围不符") from None
        except inventory.StaleOffer:
            raise HTTPException(409, "快照冲突或过期") from None
        except ValueError:
            raise HTTPException(422, "商品或报价不符合契约") from None

    return {"result": await run_in_threadpool(apply)}
