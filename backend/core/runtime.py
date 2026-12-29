"""Request-local read budgets and redacted OpenTelemetry spans."""

import json
import logging
import os
import random
import time
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC
from email.utils import parsedate_to_datetime
from threading import BoundedSemaphore, Event, Lock

import httpx
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.trace import StatusCode, get_current_span


class SafeLogs(SpanProcessor):
    def on_end(self, span):
        ctx = span.context
        logging.getLogger("uvicorn.error").info(
            json.dumps(
                dict(
                    trace_id=f"{ctx.trace_id:032x}",
                    span_id=f"{ctx.span_id:016x}",
                    parent=f"{span.parent.span_id:016x}" if span.parent else None,
                    operation=span.name,
                    ms=round((span.end_time - span.start_time) / 1e6),
                    status=span.status.status_code.name,
                    **span.attributes,
                ),
                ensure_ascii=False,
            )
        )


provider = TracerProvider()
provider.add_span_processor(SafeLogs())
tracer = provider.get_tracer("smartpick")
request_id = ContextVar("request_id", default="")


@contextmanager
def operation(name: str):
    with tracer.start_as_current_span(
        name, record_exception=False, set_status_on_exception=False
    ) as span:
        span.set_attribute("request_id", request_id.get())
        try:
            yield span
            span.set_status(StatusCode.OK)
        except Exception:
            span.set_status(StatusCode.ERROR)
            raise


class Budget:
    def __init__(self, seconds: float, retries: int = 2):
        self.cancelled = Event()
        self.deadline = time.monotonic() + seconds
        self.retries = retries
        self.provider_limited = False
        self.lock = Lock()

    def remaining(self) -> float:
        if self.cancelled.is_set():
            return 0.0
        return max(0.0, self.deadline - time.monotonic())

    def reserve(self, delay: float) -> bool:
        with self.lock:
            if self.retries <= 0 or self.remaining() <= delay + 0.05:
                return False
            self.retries -= 1
            return True


current: ContextVar[Budget | None] = ContextVar("read_budget", default=None)


def budget() -> Budget:
    return current.get() or Budget(12)


upstream = BoundedSemaphore(int(os.getenv("SMARTPICK_UPSTREAM_CONCURRENCY", "8")))


@contextmanager
def capacity():
    if budget().provider_limited:
        get_current_span().set_attribute("provider_limited", True)
        raise httpx.PoolTimeout("provider limited for this turn")
    if not upstream.acquire(False):
        get_current_span().set_attribute("saturated", True)
        raise httpx.PoolTimeout("provider busy")
    try:
        yield
    finally:
        upstream.release()


def backoff(response: httpx.Response | None, attempt: int) -> float:
    header = response.headers.get("Retry-After") if response is not None else None
    if header:
        try:
            if header.isascii() and header.isdecimal():
                return float(header)
            date = parsedate_to_datetime(header)
            if date.tzinfo is None:
                date = date.replace(tzinfo=UTC)
            return max(0, date.timestamp() - time.time())
        except (ValueError, TypeError, OverflowError):
            pass
    return random.uniform(0.05, 0.15) * 2**attempt


def retry_read[T](call: Callable[[], T]) -> T:
    limit = budget()
    span = get_current_span()
    for attempt in range(3):
        if limit.remaining() <= 0:
            raise httpx.ReadTimeout("turn expired")
        try:
            return call()
        except (
            httpx.NetworkError,
            httpx.TimeoutException,
            httpx.RemoteProtocolError,
            httpx.HTTPStatusError,
        ) as exc:
            response = getattr(exc, "response", None)
            status = response.status_code if response is not None else None
            span.set_attribute("failure", str(status or type(exc).__name__))
            if status is not None and status not in (429, 500, 502, 503, 504):
                raise
            delay = backoff(response, attempt)
            if isinstance(exc, httpx.PoolTimeout) or attempt == 2 or not limit.reserve(delay):
                if status == 429:
                    limit.provider_limited = True
                span.set_attribute("exhausted", True)
                raise
            span.set_attribute("retries", attempt + 1)
            limit.cancelled.wait(delay)
    raise AssertionError("unreachable")
