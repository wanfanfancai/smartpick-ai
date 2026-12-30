"""One-shot integration jobs. Schedule outside the API process."""

import argparse
import json
import uuid

import httpx

from backend.core.inventory import StaleOffer, apply_feed
from backend.core.partner import DeliveryError, configured, validate_bindings
from backend.core.repository import db
from backend.core.runtime import request_id
from backend.integrations.retail import RetailAPI
from backend.visits.outbox import dispatch, reconcile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["pull", "dispatch", "reconcile", "replay"])
    parser.add_argument("--store", type=int, required=True, choices=range(4))
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--event")
    parser.add_argument("--after", default="", help="reconcile after the previous event ID")
    args = parser.parse_args()
    if not 1 <= args.limit <= 100 or (args.action == "replay") != bool(args.event):
        parser.error("limit must be 1..100; only replay requires --event")
    validate_bindings()
    sid = args.store
    cfg = configured(sid)
    if not cfg:
        parser.error("store not configured")
    request_id.set(uuid.uuid4().hex)
    with httpx.Client(trust_env=False) as client:
        api = RetailAPI(cfg, client)
        if args.action == "pull":
            try:
                snapshot = api.pull()
                with db.begin() as conn:
                    result = apply_feed(conn, sid, cfg, snapshot)
            except (StaleOffer, DeliveryError) as exc:
                raise SystemExit(str(exc)) from None
            print(
                json.dumps(
                    dict(result=result, revision=snapshot.revision, request_id=request_id.get())
                )
            )
        elif args.action == "reconcile":
            report = reconcile(sid, cfg, api, args.limit, args.after)
            print(json.dumps(report))
            if any(r["remote"] != "applied" or r["state"] != "done" for r in report):
                raise SystemExit(1)
        else:
            results = []
            for _ in range(1 if args.event else args.limit):
                result = dispatch(sid, cfg, api, args.event)
                if result == "idle":
                    break
                results.append(result)
            print(json.dumps(results))
            if (args.event and not results) or any(r != "done" for r in results):
                raise SystemExit(1)


if __name__ == "__main__":
    main()
