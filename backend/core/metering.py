"""Per-attempt ledger. Integer nanoyuan, UTC days, no request bodies."""

import logging
import os
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from time import monotonic

import httpx
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError

from backend.core.repository import db, query
from backend.core.runtime import budget, operation, request_id, tool

log = logging.getLogger("uvicorn.error")


class Rate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    input: int = Field(ge=0, le=10**9)
    cached: int = Field(ge=0, le=10**9)
    output: int = Field(ge=0, le=10**9)
    reserve: int = Field(gt=0, le=10**15)


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: str = Field(pattern=r"^[\w.-]{1,48}$")
    daily: dict[str, int]
    models: dict[str, Rate]


def usage_parts(raw, kind):
    if not isinstance(raw, dict):
        return None
    details = raw.get("prompt_tokens_details") or {}
    if not isinstance(details, dict):
        return None
    cached = details.get("cached_tokens", 0)
    prompt = raw.get("prompt_tokens")
    output = raw.get("completion_tokens")
    if kind == "embedding":
        prompt = raw.get("prompt_tokens", raw.get("total_tokens"))
        output = 0
    if not all(type(n) is int and 0 <= n <= 10**9 for n in (prompt, cached, output)):
        return None
    if cached > prompt or raw.get("total_tokens", prompt + output) != prompt + output:
        return None
    return prompt - cached, cached, output


class Call:
    def __init__(self, model: str, kind: str, attempt: int, span):
        self.span = span
        self.usage = None
        self.start = None
        self.first = False
        raw = os.getenv("SMARTPICK_AI_POLICY")
        policy = Policy.model_validate_json(raw) if raw else None
        merchant = budget().merchant
        self.rate = policy.models.get(model) if policy else None
        self.limit = policy.daily.get(str(merchant)) if policy else None
        if policy and (not self.rate or self.limit is None or not 0 <= self.limit <= 10**17):
            raise ValueError("unconfigured budget")
        self.params = dict(
            id=uuid.uuid4().hex,
            day=datetime.now(UTC).date().isoformat(),
            merchant=merchant,
            request_id=request_id.get(),
            tool=tool.get(),
            model=model,
            kind=kind,
            attempt=attempt,
            tariff=policy.version if policy else "unpriced",
            reserved=self.rate.reserve if self.rate else 0,
        )

    def reserve(self):
        p = self.params
        with db.begin() as conn:
            query(conn, "insert into ai_days values(:day,:merchant,0) on conflict do nothing", **p)
            if self.rate:
                result = query(
                    conn,
                    """update ai_days set held=held+:reserved
                  where day=:day and merchant=:merchant and held+:reserved<=:ceiling""",
                    ceiling=self.limit,
                    **p,
                )
                if not result.rowcount:
                    raise ValueError("daily limit")
            query(
                conn,
                """insert into ai_calls
                (id,day,merchant,request_id,tool,model,kind,attempt,tariff,reserved,status)
                values(:id,:day,:merchant,:request_id,:tool,:model,:kind,:attempt,:tariff,:reserved,'pending')""",
                **p,
            )
        self.start = monotonic()

    def token(self):
        if not self.first:
            self.span.set_attribute("first_token_ms", round((monotonic() - self.start) * 1000))
            self.first = True

    def settle(self, status):
        parts = usage_parts(self.usage, self.params["kind"])
        cost = None
        if parts:
            for key, value in zip(
                ("input_tokens", "cached_tokens", "output_tokens"), parts, strict=True
            ):
                self.span.set_attribute(key, value)
            if self.rate:
                cost = sum(
                    a * b
                    for a, b in zip(
                        parts, (self.rate.input, self.rate.cached, self.rate.output), strict=True
                    )
                )
                self.span.set_attribute("cost_nano", cost)
        self.span.set_attribute("unknown_usage", parts is None)
        i, c, o = parts or (None, None, None)
        with db.begin() as conn:
            result = query(
                conn,
                """update ai_calls set status=:status,input_tokens=:i,
                cached_tokens=:c,output_tokens=:o,cost=:cost where id=:id and status='pending'""",
                status=status,
                i=i,
                c=c,
                o=o,
                cost=cost,
                **self.params,
            )
            if result.rowcount and cost is not None:
                held = query(
                    conn,
                    """update ai_days set held=held-:reserved+:cost
                    where day=:day and merchant=:merchant returning held""",
                    cost=cost,
                    **self.params,
                ).scalar_one()
                if held >= self.limit or cost > self.rate.reserve:
                    log.warning(
                        "ai_budget_alert merchant=%s held=%s", self.params["merchant"], held
                    )


@contextmanager
def metered(model: str, kind: str, attempt: int = 1):
    with operation("ai.attempt") as span:
        span.set_attributes(dict(model=model, kind=kind, attempt=attempt, tool=tool.get()))
        try:
            call = Call(model, kind, attempt, span)
            call.reserve()
        except (ValueError, SQLAlchemyError) as exc:
            span.set_attribute("blocked", True)
            budget().degraded = True
            log.warning(
                "ai_budget_block merchant=%s reason=%s", budget().merchant, type(exc).__name__
            )
            raise httpx.PoolTimeout("meter unavailable or budget exhausted") from None
        status = "failed"
        try:
            yield call
            status = "ok"
        except BaseException:
            span.set_attribute("attempt_failed", True)
            raise
        finally:
            try:
                call.settle(status)
            except (SQLAlchemyError, OverflowError):
                log.error("ai_settlement_pending id=%s", call.params["id"])
