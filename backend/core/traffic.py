"""Single-process fixed-window quotas, shared by stores of the same merchant."""

import math
import os
import re
import time
import uuid
from collections import Counter
from threading import Lock

from langsmith import tracing_context
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse

from backend.core.access import digest
from backend.core.runtime import Budget, current, operation, request_id
from backend.core.security import same_origin_write, security_event


class Quotas:
    clock = staticmethod(time.monotonic)

    def __init__(self):
        self.window = -1
        self.counts = Counter()
        self.lock = Lock()
        self.personal = int(os.getenv("SMARTPICK_VISITOR_RPM", "120"))
        self.login = int(os.getenv("SMARTPICK_LOGIN_RPM", "12"))
        self.merchant = int(os.getenv("SMARTPICK_MERCHANT_RPM", "1200"))

    def check(self, request: Request) -> int:
        path = request.url.path
        match = re.match(r"/api/(shop|staff)/0*([0-3])(?:/|$)", path)
        staff = path.startswith("/api/staff/")
        token = request.cookies.get("staff" if staff else "visitor")
        host = request.client.host if request.client else "local"
        keys = [("user:" + digest(token or host), self.personal), ("ip:" + host, 5 * self.personal)]
        if match:
            keys.append(("merchant:" + str(int(match[2]) // 2), self.merchant))
        if request.method == "POST" and re.fullmatch(r"/api/staff/[^/]+/login/?", path):
            keys.append(("login-ip:" + host, self.login))
        with self.lock:
            now = self.clock()
            if self.window != int(now // 60):
                self.counts.clear()
                self.window = int(now // 60)
            if any(self.counts[k] >= limit for k, limit in keys):
                return math.ceil(60 - now % 60)
            self.counts.update(k for k, _ in keys)
            return 0


class Traffic:
    def __init__(self, app):
        self.app = app
        self.quotas = Quotas()
        self.seconds = float(os.getenv("SMARTPICK_TURN_SECONDS", "15"))

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if not scope["path"].startswith("/api/"):

            async def page_headers(message):
                if message["type"] == "http.response.start":
                    headers = MutableHeaders(scope=message)
                    headers["X-Frame-Options"] = "DENY"
                    headers["X-Content-Type-Options"] = "nosniff"
                    headers["Referrer-Policy"] = "no-referrer"
                await send(message)

            return await self.app(scope, receive, page_headers)
        req = Request(scope)
        req.state.request_id = uuid.uuid4().hex
        rid = request_id.set(req.state.request_id)
        turn = Budget(self.seconds)
        match = re.match(r"/api/(shop|staff)/0*([0-3])(?:/|$)", req.url.path)
        if match:
            turn.merchant = int(match[2]) // 2
        timer = current.set(turn)
        try:
            with tracing_context(enabled=False), operation("http.request") as span:
                streaming = False
                first = True
                completed = False

                async def respond(message):
                    nonlocal streaming, first, completed
                    if message["type"] == "http.response.start":
                        headers = MutableHeaders(scope=message)
                        streaming = headers.get("content-type", "").startswith("text/event-stream")
                        headers["X-Request-ID"] = req.state.request_id
                        headers["X-Trace-ID"] = f"{span.get_span_context().trace_id:032x}"
                        headers.setdefault("Cache-Control", "no-store")
                        headers["X-Content-Type-Options"] = "nosniff"
                        headers["Referrer-Policy"] = "no-referrer"
                        route = getattr(scope.get("route"), "path", "")
                        if message["status"] == 403 and route.endswith("/login"):
                            security_event("staff_login_denied")
                        span.set_attribute("http_status", message["status"])
                        span.set_attribute(
                            "route", getattr(scope.get("route"), "path", "unmatched")
                        )
                        span.set_attribute("method", req.method)
                    await send(message)
                    if streaming and message.get("body"):
                        if first:
                            span.set_attribute(
                                "first_sse_ms", round((time.monotonic() - turn.started) * 1000)
                            )
                            first = False
                        if message["body"].startswith(b'data: {"kind": "done"'):
                            completed = True

                if not same_origin_write(req):
                    security_event("cross_origin_write_blocked")
                    return await JSONResponse({"detail": "请从同源页面重新操作"}, 403)(
                        scope, receive, respond
                    )
                delay = self.quotas.check(req)
                if delay:
                    span.set_attribute("limited", True)
                    if scope["path"].rstrip("/").endswith("/login"):
                        security_event("staff_login_limited")
                    return await JSONResponse(
                        {"detail": "请求频繁，请稍后再试"}, 429, {"Retry-After": str(delay)}
                    )(scope, receive, respond)
                path = scope["path"].rstrip("/")
                limit = (
                    5 * 1024 * 1024 + 64 * 1024
                    if re.fullmatch(r"/api/staff/[^/]+/knowledge", path)
                    else (
                        1_500_000 if re.fullmatch(r"/api/shop/[^/]+/inspect", path) else 128 * 1024
                    )
                )
                if req.method not in {"GET", "HEAD", "OPTIONS"}:
                    try:
                        size = int(req.headers.get("content-length", "0"))
                    except ValueError:
                        size = -1
                    if size < 0 or size > limit:
                        security_event("request_size_blocked")
                        return await JSONResponse({"detail": "请求体超过限制或长度无效"}, 413)(
                            scope, receive, respond
                        )

                total = 0

                async def bounded_receive():
                    nonlocal total
                    message = await receive()
                    total += len(message.get("body", b""))
                    if total > limit:
                        security_event("request_size_blocked")
                        raise HTTPException(413, "请求体超过限制")
                    return message

                try:
                    await self.app(scope, bounded_receive, respond)
                finally:
                    span.set_attribute("degraded", turn.degraded)
                    if streaming:
                        span.set_attribute("interrupted", not completed)
                        span.set_attribute("model_interrupted", turn.model_interrupted)
                        turn.cancelled.set()
        finally:
            current.reset(timer)
            request_id.reset(rid)
