import os
import secrets

from fastapi import HTTPException, Request

from backend.core.repository import store, stores


def owner(req: Request):
    if not req.cookies.get("visitor"):
        raise HTTPException(401, "请刷新页面")
    return req.cookies["visitor"]


def staff(req: Request, store_id: int):
    if req.cookies.get("staff") != keys[store(store_id)]:
        raise HTTPException(403, "请重新进入本店工作台")


keys = [secrets.token_urlsafe() for _ in stores]
pin = os.getenv("STAFF_PIN", "2468")
