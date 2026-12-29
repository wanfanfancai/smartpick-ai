"""Operator-only UTC cost ledger and optional redacted span summaries."""

import argparse
import json
import math
import sys
from collections import defaultdict
from datetime import UTC, date, datetime, time

from backend.core.repository import db, query, rows


def costs(day: date, merchant: int) -> dict:
    start = int(datetime.combine(day, time.min, UTC).timestamp())
    with db.connect() as conn:
        visits = query(
            conn,
            """select count(*) from visits where s in (:a,:b)
            and created>=:start and created<:end""",
            a=merchant * 2,
            b=merchant * 2 + 1,
            start=start,
            end=start + 86400,
        ).scalar_one()
        groups = rows(
            conn,
            """select model,tool,kind,tariff,status,count(*) as calls,
            sum(case when attempt>1 then 1 else 0 end) as retries,
            count(*)-count(input_tokens) as unknown_usage,
            count(*)-count(cost) as unknown_cost,
            sum(input_tokens) as uncached,sum(cached_tokens) as cached,
            sum(output_tokens) as output,sum(cost) as known_nano,
            sum(case when cost is null then reserved else 0 end) as unresolved_nano
            from ai_calls where day=:day and merchant=:m
            group by model,tool,kind,tariff,status order by model,tool,kind,tariff,status""",
            day=day.isoformat(),
            m=merchant,
        )
    known = sum(int(g["known_nano"] or 0) for g in groups)
    unknown = sum(g["unknown_cost"] for g in groups)
    return dict(
        day=day.isoformat(),
        merchant=merchant,
        bookings=visits,
        known_nano=known,
        unknown_cost=unknown,
        per_booking_nano=known / visits if visits and not unknown else None,
        breakdown=groups,
    )


def percentiles(values):
    ordered = sorted(values)
    return (
        {f"p{p}": ordered[math.ceil(len(ordered) * p / 100) - 1] for p in (50, 95, 99)}
        if ordered
        else None
    )


def metrics(lines, day: date, merchant: int):
    groups = defaultdict(dict)
    degraded_requests = set()
    for line in lines:
        try:
            item = json.loads(line[line.index("{") :])
        except ValueError:
            continue
        if item.get("day") != day.isoformat() or item.get("merchant") != merchant:
            continue
        if "span_id" not in item or "ms" not in item:
            continue
        if item.get("operation") == "http.request" and item.get("degraded"):
            degraded_requests.add(item["request_id"])
        key = (item["operation"], item.get("model"), item.get("route"))
        groups[key][item["span_id"]] = item
    for (operation, model, route), items in groups.items():
        samples = list(items.values())

        def failed(s):
            return (
                s["status"] != "OK"
                or s.get("failed")
                or s.get("interrupted")
                or s.get("http_status", 200) >= 400
                or (s.get("failure") and not s.get("retries"))
            )

        n = len(samples)
        yield dict(
            operation=operation,
            model=model,
            route=route,
            n=n,
            success_rate=sum(not failed(s) for s in samples) / n,
            degraded_rate=sum(
                bool(
                    s.get("degraded")
                    or (model and failed(s) and s.get("request_id") in degraded_requests)
                    or s.get("blocked")
                    or s.get("failed")
                    or (operation.startswith("tool.") and failed(s))
                )
                for s in samples
            )
            / n,
            model_interruptions=sum(s.get("model_interrupted", False) for s in samples),
            interruptions=sum(s.get("interrupted", False) for s in samples),
            **{
                key: percentiles([s[key] for s in samples if key in s])
                for key in ("ms", "first_sse_ms", "first_token_ms")
            },
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--day", type=date.fromisoformat, default=datetime.now(UTC).date())
    parser.add_argument("--merchant", type=int, choices=(0, 1), required=True)
    parser.add_argument("--logs", action="store_true", help="read application logs from stdin")
    args = parser.parse_args()
    result = costs(args.day, args.merchant)
    if args.logs:
        result["metrics"] = list(metrics(sys.stdin, args.day, args.merchant))
    print(json.dumps(result, default=int, ensure_ascii=False, indent=2))
