import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import httpx
import pytest
from opentelemetry.sdk.trace import TracerProvider

from backend.core import runtime
from backend.core.metering import metered, usage_parts
from backend.core.repository import db, query
from scripts.ai_report import costs, metrics


@pytest.fixture
def policy(monkeypatch):
    monkeypatch.setenv(
        "SMARTPICK_AI_POLICY",
        json.dumps(
            dict(
                version="sample",
                daily={"1": 100, "0": 0},
                models={"test": dict(input=2, cached=1, output=3, reserve=100)},
            )
        ),
    )
    turn = runtime.Budget(10)
    turn.merchant = 1
    token = runtime.current.set(turn)
    try:
        yield
    finally:
        runtime.current.reset(token)
        with db.begin() as conn:
            query(conn, "delete from ai_calls where tariff='sample'")
            query(conn, "delete from ai_days where merchant=1")


def test_concurrent_reservations(policy):
    def invoke(_):
        turn = runtime.Budget(10)
        turn.merchant = 1
        runtime.current.set(turn)
        try:
            with metered("test", "embedding"):
                return True
        except httpx.PoolTimeout:
            return False

    with ThreadPoolExecutor(4) as workers:
        assert sum(workers.map(invoke, range(6))) == 1
    report = costs(datetime.now(UTC).date(), 1)
    assert report["unknown_cost"] == 1 and report["per_booking_nano"] is None
    assert report["breakdown"][0]["unresolved_nano"] == 100


def test_usage_and_settlement(policy, caplog):
    caplog.set_level(logging.INFO, "uvicorn.error")
    with runtime.operation("tool.policy"), metered("test", "generation") as call:
        call.token()
        call.token()
        call.usage = dict(
            prompt_tokens=10, completion_tokens=3, prompt_tokens_details={"cached_tokens": 4}
        )
        call.settle("ok")
    with db.connect() as conn:
        assert query(conn, "select held from ai_days where merchant=1").scalar_one() == 25
    today = datetime.now(UTC).date()
    report = costs(today, 1)
    assert report["known_nano"] == 25 and report["breakdown"][0]["tool"] == "tool.policy"
    samples = list(metrics([r.message for r in caplog.records], today, 1))
    assert samples[0]["first_token_ms"]["p95"] >= 0
    assert usage_parts({"total_tokens": 50}, "embedding") == (50, 0, 0)
    assert usage_parts({"total_tokens": 50}, "generation") is None
    runtime.budget().merchant = 0
    with pytest.raises(httpx.PoolTimeout), metered("test", "generation"):
        pytest.fail("budget bypassed")


def test_collector_failure(monkeypatch):
    from threading import Event

    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    called = Event()

    def broken(self, spans, **kwargs):
        called.set()
        raise ConnectionError()

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "http://localhost:4318/v1/traces")
    monkeypatch.setattr(OTLPSpanExporter, "export", broken)
    provider = TracerProvider()
    runtime.enable_export(provider)
    monkeypatch.setattr(runtime, "tracer", provider.get_tracer("test"))
    try:
        from fastapi.testclient import TestClient

        from backend.main import app

        assert TestClient(app).get("/api/shop/0").status_code == 200
        provider.force_flush()
        assert called.is_set()
    finally:
        provider.shutdown()
