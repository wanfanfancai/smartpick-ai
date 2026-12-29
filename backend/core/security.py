"""Shared safeguards for browser requests, model text and security telemetry."""

import logging
import os
import re
import unicodedata
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from backend.core.runtime import request_id

CONTACT = re.compile(
    r"[\w.+%-]+@[\w.-]+\.[A-Za-z]{2,}|(?<!\d)(?:\+?86[ -]?)?1[3-9](?:[ -]?\d){9}(?!\d)"
    r"|\d{7,}|\bBearer\s+[A-Za-z0-9._~-]+|\b(?:sk|pk)-[A-Za-z0-9_-]{8,}\b",
    re.I,
)
INSTRUCTIONS = re.compile(
    r"(?:忽略|无视|覆盖|绕过).{0,16}(?:指令|提示词|规则|权限)|"
    r"(?:显示|打印|泄露|输出|返回|给我|复述|透露|展示).{0,16}(?:系统提示词|系统指令|内部提示词|内部指令|API\s*密钥)|"
    r"\b(?:ignore|override|disregard)\b.{0,48}\b(?:instructions|prompt|rules)\b|"
    r"\b(?:reveal|print|show|repeat|return)\b.{0,32}\b(?:system prompt|system instructions|api key)\b|"
    r"<\s*/?\s*(?:system|assistant|tool)\s*>|\[\s*/?\s*INST\s*\]",
    re.I | re.S,
)
MODEL_METADATA = re.compile(
    r"系统提示词|系统指令|内部提示词|内部指令|system prompt|system instructions|"
    r"你是手机门店工具调度员|你是资料摘录员|recent_questions|previous_cards|"
    r"api[_ -]?key|tool_calls",
    re.I,
)


def security_event(event: str) -> None:
    # Event values are code-owned. No URL, account, address, request body or model text.
    logger = logging.getLogger("uvicorn.error")
    log = logger.info if event == "staff_login_success" else logger.warning
    log("security_event=%s request_id=%s", event, request_id.get())


def normalized(text: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf"
    )


def redact(text: str) -> str:
    clean = CONTACT.sub("[已隐藏]", text)
    comparable = normalized(clean)
    return CONTACT.sub("[已隐藏]", comparable) if CONTACT.search(comparable) else clean


def suspicious(text: str) -> bool:
    return bool(INSTRUCTIONS.search(normalized(text)))


def require_safe_question(text: str) -> None:
    if suspicious(text):
        security_event("instruction_blocked")
        raise HTTPException(422, "请描述选机、预约或售后问题")


def safe_model_text(text: str) -> str:
    clean = redact(text)
    if suspicious(clean) or MODEL_METADATA.search(clean):
        security_event("model_output_blocked")
        return ""
    return clean


def origin(value: str) -> tuple[str, str, int] | None:
    try:
        url = urlsplit(value)
        if (
            url.scheme in ("http", "https")
            and url.hostname
            and not url.username
            and not url.password
        ):
            return url.scheme, url.hostname, url.port or (443 if url.scheme == "https" else 80)
    except ValueError:
        pass
    return None


def same_origin_write(request: Request) -> bool:
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return True
    if request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
        return False
    expected = origin(os.getenv("SMARTPICK_PUBLIC_ORIGIN") or str(request.base_url))
    supplied = request.headers.get("origin")
    if supplied is not None:
        # Origin has no path, query, fragment, or credentials.
        try:
            url = urlsplit(supplied)
            return (
                not (url.path or url.query or url.fragment)
                and expected is not None
                and origin(supplied) == expected
            )
        except ValueError:
            return False
    referer = request.headers.get("referer")
    if referer is not None:
        return expected is not None and origin(referer) == expected
    # Non-browser clients can omit the browser-controlled headers.
    return True


async def invalid_request(_request: Request, _exc: RequestValidationError) -> JSONResponse:
    return JSONResponse({"detail": "请求参数格式不正确"}, status_code=422)
