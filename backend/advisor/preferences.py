"""Opt-in merchant defaults. Explicit session overrides include cleared fields."""

import json
import time
import uuid

from fastapi import APIRouter, HTTPException, Request
from pydantic import ConfigDict, Field, StrictBool

from backend.advisor.guide import explicit_changes
from backend.core.access import digest, owner
from backend.core.repository import db, query, store
from backend.core.schemas import Needs

router = APIRouter(prefix="/api/shop/{store_id}/preferences")


class Preference(Needs):
    model_config = ConfigDict(extra="forbid", strict=True)
    model: str | None = Field(None, pattern="^(17pro|17|air|16|17promax|16e)$")
    consent: StrictBool
    version: str = Field("", max_length=32)


def scope(store_id: int, request: Request) -> dict:
    return dict(merchant=store(store_id) // 2, visitor=digest(owner(request)))


def load(conn, merchant: int, visitor: str) -> dict | None:
    record = (
        query(
            conn,
            "select version,updated,expires,settings,enabled from preferences where merchant=:merchant and visitor=:visitor",
            merchant=merchant,
            visitor=visitor,
        )
        .mappings()
        .first()
    )
    if not record:
        return None
    return dict(
        version=record["version"],
        updated=record["updated"],
        expires=record["expires"],
        active=bool(record["enabled"] and record["expires"] > time.time()),
        source="用户手动保存",
        needs=json.loads(record["settings"]),
    )


def overrides(turns: list[dict]) -> dict:
    newer = {}
    for turn in reversed(turns):
        if turn.get("overrides_explicit"):
            return {**turn["overrides"], **newer}
        if turn.get("mode") != "预约服务":
            patch = explicit_changes(
                turn["question"], comparing=any(r["tool"] == "compare" for r in turn["results"])
            )
            for field, value in patch.items():
                newer.setdefault(field, value)
    return newer


def effective(store_id: int, visitor: str, turns: list[dict]) -> dict:
    with db.connect() as conn:
        saved = load(conn, store_id // 2, visitor)
    defaults = saved["needs"] if saved and saved["active"] else {}
    return Needs.model_validate({**defaults, **overrides(turns)}).model_dump(exclude_none=True)


@router.get("")
def read(store_id: int, request: Request):
    with db.connect() as conn:
        return load(conn, **scope(store_id, request))


@router.put("")
def save(store_id: int, request: Request, payload: Preference):
    needs = payload.model_dump(exclude={"consent", "version"}, exclude_none=True)
    if not payload.consent or not needs or any(value == 0 for value in needs.values()):
        raise HTTPException(422, "请填写偏好并同意保存")
    key = scope(store_id, request)
    now = int(time.time())
    with db.begin() as conn:
        if payload.version:
            sql = """update preferences set version=:version,updated=:now,expires=:expiry,
                settings=:settings,enabled=1 where merchant=:merchant and visitor=:visitor and version=:old"""
        else:
            sql = """insert into preferences(merchant,visitor,version,updated,expires,settings,enabled)
                values(:merchant,:visitor,:version,:now,:expiry,:settings,1) on conflict do nothing"""
        if not query(
            conn,
            sql,
            **key,
            old=payload.version,
            version=uuid.uuid4().hex,
            now=now,
            expiry=now + 30 * 86400,
            settings=json.dumps(needs),
        ).rowcount:
            raise HTTPException(409, "偏好已变更，请重新打开")
        return load(conn, **key)


@router.post("/revoke")
def revoke(store_id: int, request: Request):
    key = scope(store_id, request)
    with db.begin() as conn:
        query(
            conn,
            """update preferences set enabled=0,updated=:now,version=:version
            where merchant=:merchant and visitor=:visitor and enabled=1""",
            **key,
            now=int(time.time()),
            version=uuid.uuid4().hex,
        )
        return load(conn, **key)


@router.delete("")
def delete(store_id: int, request: Request):
    with db.begin() as conn:
        query(
            conn,
            "delete from preferences where merchant=:merchant and visitor=:visitor",
            **scope(store_id, request),
        )
    return None
