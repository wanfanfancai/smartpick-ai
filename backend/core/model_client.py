import atexit
import os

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


def _complete(**options) -> httpx.Response:
    return provider_post("/chat/completions", **options)


def provider_post(path: str, **options) -> httpx.Response:
    with operation("model" + path) as span:

        count = 0
        kind = "embedding" if path == "/embeddings" else "generation"

        def attempt():
            nonlocal count
            count += 1
            with capacity(), metered(options["json"]["model"], kind, count) as call:
                response = _client.post(
                    MODEL_URL.rstrip("/") + path, timeout=min(10, budget().remaining()), **options
                )
                span.set_attribute("http_status", response.status_code)
                call.span.set_attribute("http_status", response.status_code)
                if response.is_error:
                    try:
                        call.usage = response.json().get("usage")
                    except (ValueError, AttributeError):
                        pass
                response.raise_for_status()
                call.usage = response.json().get("usage")
                return response

        try:
            return retry_read(attempt)
        except (httpx.HTTPError, ValueError, AttributeError):
            budget().degraded = True
            span.set_attribute("degraded", True)
            raise
