import atexit
import json
import os
from collections.abc import Iterator

import httpx

from backend.core.metering import metered
from backend.core.runtime import budget, capacity, operation, retry_read

MODEL_KEY = os.getenv("SMARTPICK_KEY") or os.getenv("DASHSCOPE_API_KEY")
MODEL_URL = (
    os.getenv("SMARTPICK_URL")
    or (os.getenv("DASHSCOPE_BASE_URL") if not os.getenv("SMARTPICK_KEY") else None)
    or "https://dashscope.aliyuncs.com/compatible-mode/v1"
)


# Reuse model connections across turns.
_client = httpx.Client(timeout=httpx.Timeout(10, connect=4))
atexit.register(_client.close)


def enabled() -> bool:
    return bool(MODEL_KEY)


def _headers() -> dict[str, str]:
    if not MODEL_KEY:
        raise ValueError("model unavailable")
    return {"Authorization": "Bearer " + MODEL_KEY}


def complete(*, json: dict) -> dict:
    return _post("/chat/completions", json)


def embeddings(*, json: dict) -> dict:
    return _post("/embeddings", json)


def _post(path: str, payload: dict) -> dict:
    headers = _headers()
    with operation("model" + path) as span:
        count = 0
        kind = "embedding" if path == "/embeddings" else "generation"

        def attempt():
            nonlocal count
            count += 1
            with capacity(), metered(payload["model"], kind, count) as call:
                response = _client.post(
                    MODEL_URL.rstrip("/") + path,
                    timeout=min(10, budget().remaining()),
                    headers=headers,
                    json=payload,
                )
                span.set_attribute("http_status", response.status_code)
                call.span.set_attribute("http_status", response.status_code)
                if response.is_error:
                    try:
                        call.usage = response.json().get("usage")
                    except (ValueError, AttributeError):
                        pass
                response.raise_for_status()
                data = response.json()
                call.usage = data.get("usage")
                return data

        try:
            return retry_read(attempt)
        except (httpx.HTTPError, ValueError, AttributeError):
            budget().degraded = True
            span.set_attribute("degraded", True)
            raise


def stream(payload: dict) -> Iterator[str | int]:
    """Yield content deltas and reported token totals. Never replay a partial stream."""
    headers = _headers()
    with (
        operation("model.stream"),
        capacity(),
        metered(payload["model"], "generation") as call,
        _client.stream(
            "POST",
            MODEL_URL.rstrip("/") + "/chat/completions",
            json={**payload, "stream": True, "stream_options": {"include_usage": True}},
            timeout=min(10, budget().remaining()),
            headers=headers,
        ) as response,
    ):
        call.span.set_attribute("http_status", response.status_code)
        response.raise_for_status()
        for line in response.iter_lines():
            if not budget().remaining():
                raise httpx.ReadTimeout("expired")
            if not line.startswith("data:"):
                continue
            value = line[5:].strip()
            if value == "[DONE]":
                return
            data = json.loads(value)
            if data.get("usage"):
                call.usage = data["usage"]
                yield int(data["usage"]["total_tokens"])
            for choice in data.get("choices", []):
                if content := choice["delta"].get("content"):
                    if not isinstance(content, str):
                        raise ValueError("invalid model delta")
                    call.token()
                    yield content
        raise httpx.RemoteProtocolError("incomplete model stream")
