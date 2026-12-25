import atexit
import os

import httpx

MODEL_KEY = os.getenv("SMARTPICK_KEY") or os.getenv("DASHSCOPE_API_KEY")
MODEL_URL = (
    os.getenv("SMARTPICK_URL")
    or (os.getenv("DASHSCOPE_BASE_URL") if not os.getenv("SMARTPICK_KEY") else None)
    or "https://dashscope.aliyuncs.com/compatible-mode/v1"
)


# Reuse model connections across turns. Only retry failures before a request is sent.
_client = httpx.Client(timeout=httpx.Timeout(10, connect=4))
atexit.register(_client.close)


def _complete(**options) -> httpx.Response:
    endpoint = MODEL_URL.rstrip("/") + "/chat/completions"
    try:
        return _client.post(endpoint, **options)
    except (httpx.ConnectError, httpx.ConnectTimeout):
        return _client.post(endpoint, **options)
