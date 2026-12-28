"""Single-process fixed-window quotas, shared by stores of the same merchant."""

import math
import os
import re
import time
import uuid
from collections import Counter
from threading import Lock

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import JSONResponse

from backend.core.access import digest
from backend.core.runtime import Budget, current, operation, request_id


class Quotas:
    clock = staticmethod(time.monotonic)

    def __init__(self):
        self.window = -1
        self.counts = Counter()
        self.lock = Lock()
        self.personal = int(os.getenv("SMARTPICK_VISITOR_RPM", "120"))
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
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)
        req = Request(scope)
        req.state.request_id = uuid.uuid4().hex
        rid = request_id.set(req.state.request_id)
        timer = current.set(Budget(self.seconds))
        try:
            with operation("http.request") as span:

                async def respond(message):
                    if message["type"] == "http.response.start":
                        headers = MutableHeaders(scope=message)
                        headers["X-Request-ID"] = req.state.request_id
                        headers["X-Trace-ID"] = f"{span.get_span_context().trace_id:032x}"
                        headers.setdefault("Cache-Control", "no-store")
                        span.set_attribute("http_status", message["status"])
                        span.set_attribute(
                            "route", getattr(scope.get("route"), "path", "unmatched")
                        )
                        span.set_attribute("method", req.method)
                    await send(message)

                delay = self.quotas.check(req)
                if delay:
                    span.set_attribute("limited", True)
                    return await JSONResponse(
                        {"detail": "请求频繁，请稍后再试"}, 429, {"Retry-After": str(delay)}
                    )(scope, receive, respond)
                await self.app(scope, receive, respond)
        finally:
            current.reset(timer)
            request_id.reset(rid)
