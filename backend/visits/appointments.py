from fastapi import APIRouter, HTTPException, Request

from backend.core.access import audit, owner, staff
from backend.core.repository import db, rows, store
from backend.core.schemas import Action, Booking
from backend.visits.visit_service import create_visit, transition

router = APIRouter()


@router.post("/api/shop/{store_id}/visits")
def reserve(store_id: int, payload: Booking, request: Request):
    with db.begin() as connection:
        return create_visit(connection, store_id, payload, owner(request))


@router.get("/api/mine")
def mine(request: Request):
    with db.connect() as connection:
        return rows(
            connection,
            "select id,s,i,nick,slot,status,summary,price from visits where owner=:o order by created desc",
            o=owner(request),
        )


@router.patch("/api/shop/{store_id}/visits/{id}")
def change(store_id: int, id: str, payload: Action, request: Request):
    with db.begin() as connection:
        result = rows(
            connection, "select * from visits where id=:id and s=:s", id=id, s=store(store_id)
        )
        if not result:
            raise HTTPException(404, "找不到预约")
        visit = result[0]
        actor = None
        if payload.status != "已取消" or visit["owner"] != request.cookies.get("visitor"):
            actor = staff(request, store_id, "visits")
        transition(connection, visit, payload.status)
        if actor and visit["status"] != payload.status:
            audit(connection, request, actor, store_id, "visit." + payload.status, id)
    return True
