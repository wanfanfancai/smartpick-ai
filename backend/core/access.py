"""Visitor identity and scoped employee sessions."""

import hashlib
import os
import re
import secrets
import time
import uuid
from dataclasses import dataclass
from threading import BoundedSemaphore, Lock

from fastapi import HTTPException, Request, Response

from backend.core.repository import db, query, rows, store
from backend.core.security import security_event

SESSION_SECONDS = 8 * 3600
DEMO_SECONDS = 3600
PERMISSIONS = {
    "clerk": {"desk", "visits", "handoffs", "knowledge_read"},
    "manager": {"desk", "visits", "offers", "handoffs", "knowledge_read", "audit"},
    "knowledge_admin": {"knowledge_read", "knowledge_write"},
    "demo": {"desk", "visits", "offers", "handoffs", "knowledge_read", "knowledge_write", "audit"},
}
# Demo sessions expire on the server too. They never represent an employee account.
demo_sessions: dict[str, tuple[int, float]] = {}
demo_lock = Lock()
password_slots = BoundedSemaphore(2)


@dataclass(frozen=True)
class Employee:
    username: str
    role: str
    scope: int

    def public(self):
        return {
            "username": self.username,
            "role": self.role,
            "permissions": sorted(PERMISSIONS[self.role]),
        }


def demo_enabled() -> bool:
    return os.getenv("SMARTPICK_DEMO_AUTH") == "1"


def visitor_token(req: Request) -> str | None:
    value = req.cookies.get("visitor", "")
    return value if re.fullmatch(r"[a-f0-9]{48}", value) else None


def owner(req: Request):
    if token := visitor_token(req):
        return token
    raise HTTPException(401, "请刷新页面")


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def password_hash(password: str, salt: bytes | None = None) -> str:
    salt = salt if salt is not None else secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=2**17, r=8, p=1, maxmem=256 * 1024**2)
    return salt.hex() + ":" + key.hex()


def session_cookie(response: Response, token: str, seconds: int):
    response.set_cookie(
        "staff",
        token,
        httponly=True,
        samesite="strict",
        secure=os.getenv("SMARTPICK_SECURE_COOKIES") == "1",
        max_age=seconds,
    )


def login_employee(username: str, password: str, store_id: int, response: Response):
    with db.connect() as conn:
        accounts = rows(
            conn, "select * from staff_accounts where username=:u and active=1", u=username
        )
    # Match the password work factor for an unknown account.
    expected = accounts[0]["password"] if accounts else "0" * 32 + ":" + "0" * 128
    if not password_slots.acquire(False):
        security_event("staff_login_saturated")
        raise HTTPException(429, "登录请求繁忙，请稍后重试", headers={"Retry-After": "1"})
    try:
        actual = password_hash(password, bytes.fromhex(expected.split(":")[0]))
    finally:
        password_slots.release()
    if not secrets.compare_digest(actual, expected) or not accounts:
        raise HTTPException(403, "账号、密码或门店权限不匹配")
    account = accounts[0]
    identity = Employee(username, account["role"], account["scope"])
    if not in_scope(identity, store_id):
        raise HTTPException(403, "账号、密码或门店权限不匹配")
    raw = secrets.token_urlsafe(32)
    now = int(time.time())
    with db.begin() as conn:
        query(conn, "delete from staff_sessions where expires<=:t", t=now)
        query(
            conn,
            "insert into staff_sessions values(:k,:u,:t)",
            k=digest(raw),
            u=username,
            t=now + SESSION_SECONDS,
        )
    session_cookie(response, raw, SESSION_SECONDS)
    return identity.public()


def login_demo(code: str, store_id: int, response: Response):
    if not demo_enabled() or not secrets.compare_digest(
        code.encode(), os.getenv("STAFF_PIN", "2468").encode()
    ):
        raise HTTPException(403, "体验登录不可用或体验码错误")
    now = time.time()
    raw = secrets.token_urlsafe(32)
    with demo_lock:
        for token, (_, expires) in list(demo_sessions.items()):
            if expires <= now:
                demo_sessions.pop(token, None)
        demo_sessions[raw] = (store_id, now + DEMO_SECONDS)
    session_cookie(response, raw, DEMO_SECONDS)
    return Employee("demo", "demo", store_id).public()


def in_scope(identity: Employee, store_id: int) -> bool:
    scope = store(store_id) // 2 if identity.role == "knowledge_admin" else store(store_id)
    return identity.scope == scope


def staff(req: Request, store_id: int, permission: str | None = "desk") -> Employee:
    store(store_id)
    raw = req.cookies.get("staff", "")
    deny = HTTPException(403, "请重新登录或确认本店权限")
    if not raw or len(raw) > 128:
        raise deny
    cached = demo_sessions.get(raw) if demo_enabled() else None
    if cached and cached[1] > time.time():
        identity = Employee("demo", "demo", cached[0])
    else:
        with db.connect() as conn:
            matches = rows(
                conn,
                """select a.username,a.role,a.scope from staff_sessions t
                join staff_accounts a on a.username=t.username
                where t.token=:k and t.expires>:t and a.active=1""",
                k=digest(raw),
                t=int(time.time()),
            )
        if not matches:
            raise deny
        identity = Employee(**matches[0])
    if not in_scope(identity, store_id) or (
        permission and permission not in PERMISSIONS[identity.role]
    ):
        raise deny
    return identity


def revoke(req: Request, response: Response):
    raw = req.cookies.get("staff")
    if raw and len(raw) <= 128:
        with demo_lock:
            demo_sessions.pop(raw, None)
        with db.begin() as conn:
            query(conn, "delete from staff_sessions where token=:k", k=digest(raw))
    response.delete_cookie(
        "staff",
        httponly=True,
        samesite="strict",
        secure=os.getenv("SMARTPICK_SECURE_COOKIES") == "1",
    )


def audit(conn, request: Request, actor: Employee, store_id: int, action: str, target: str):
    query(
        conn,
        """insert into staff_audit(id,created,username,role,store,action,target,request_id)
        values(:id,:t,:u,:r,:s,:a,:target,:rid)""",
        id=uuid.uuid4().hex,
        t=time.time_ns() // 1_000_000,
        u=actor.username,
        r=actor.role,
        s=store_id,
        a=action,
        target=target,
        rid=getattr(request.state, "request_id", ""),
    )
