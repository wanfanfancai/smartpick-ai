import atexit
import os

import httpx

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

        def attempt():
            with capacity():
                response = _client.post(
                    MODEL_URL.rstrip("/") + path, timeout=min(10, budget().remaining()), **options
                )
                span.set_attribute("http_status", response.status_code)
                response.raise_for_status()
                return response

        return retry_read(attempt)
