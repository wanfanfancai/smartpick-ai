"""Authenticated, bounded HTTP adapter for the retail partner contract."""

import httpx

from backend.core.partner import DeliveryError, Partner, Receipt, Snapshot, VisitEvent
from backend.core.runtime import backoff


class RetailAPI:
    def __init__(self, cfg: Partner, client: httpx.Client):
        self.cfg = cfg
        self.client = client
        self.base = f"{cfg.url.rstrip('/')}/v1/{cfg.tenant}/{cfg.branch}"

    def request(self, path: str, event: VisitEvent | None = None) -> bytes:
        headers = {
            "Authorization": "Bearer " + self.cfg.token.get_secret_value(),
            "Accept-Encoding": "identity",
        }
        if event:
            headers["Idempotency-Key"] = event.event_id
            headers["Content-Type"] = "application/json"
        try:
            with self.client.stream(
                "POST" if event else "GET",
                self.base + path,
                headers=headers,
                content=event.model_dump_json().encode() if event else None,
                timeout=4,
                follow_redirects=False,
            ) as response:
                if response.status_code == 429:
                    raise DeliveryError(
                        "rate_limited", delay=int(min(86400, backoff(response, 0))) + 1
                    )
                if response.status_code >= 500:
                    raise DeliveryError("upstream")
                if response.status_code != 200:
                    raise DeliveryError(f"http_{response.status_code}", permanent=True)
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > 131072:
                        raise DeliveryError("response_size", permanent=True)
                return bytes(body)
        except httpx.TimeoutException:
            raise DeliveryError("timeout") from None
        except httpx.HTTPError:
            raise DeliveryError("transport") from None

    def pull(self) -> Snapshot:
        try:
            data = Snapshot.model_validate_json(self.request("/offers"))
            data.validate_for(self.cfg)
            return data
        except (ValueError, PermissionError):
            raise DeliveryError("invalid_snapshot", permanent=True) from None

    def receipt(self, event: VisitEvent, raw: bytes) -> Receipt:
        try:
            receipt = Receipt.model_validate_json(raw)
        except ValueError:
            raise DeliveryError("invalid_receipt", permanent=True) from None
        if any(
            getattr(receipt, key) != getattr(event, key)
            for key in ("tenant", "branch", "event_id", "visit", "seq")
        ):
            raise DeliveryError("receipt_mismatch", permanent=True)
        return receipt

    def send(self, event: VisitEvent) -> Receipt:
        return self.receipt(event, self.request("/visits", event))

    def lookup(self, event: VisitEvent) -> Receipt:
        return self.receipt(
            event, self.request(f"/visits/{event.visit}/{event.seq}/{event.event_id}")
        )
