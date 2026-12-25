"""Fetch only the approved public pages and keep a local text cache for fact checks."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import requests
from bs4 import BeautifulSoup

OUT = Path(__file__).resolve().parents[1] / "docs" / "sources"
CACHE = OUT / ".cache"
URLS = {
    "iphone17": "iphone-17/specs/",
    "air": "iphone-air/specs/",
    "iphone16": "iphone-16/specs/",
    "battery": "batteries/maximizing-performance/",
    "trade": "shop/trade-in",
    "switch": "iphone/switch/",
    "returns": "shop/help/returns_refund",
}


def fetch(entry):
    key, path = entry
    url = "https://www.apple.com.cn/" + path
    response = requests.get(url, timeout=25)
    response.raise_for_status()
    page = BeautifulSoup(response.content, "html.parser")
    title = page.title.get_text(strip=True)
    body = page.select_one("main") or page.body
    for noise in body.select("script,style,svg,nav,footer"):
        noise.decompose()
    text = body.get_text(" ", strip=True)
    if len(text) < 500 or "Apple" not in title:
        raise ValueError(url)
    (CACHE / f"{key}.txt").write_text(text, encoding="utf8")
    return key, dict(
        title=title,
        url=response.url,
        accessed=date.today().isoformat(),
        sha256=hashlib.sha256(text.encode()).hexdigest(),
    )


if __name__ == "__main__":
    CACHE.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(3) as pool:
        manifest = dict(pool.map(fetch, URLS.items()))
    (OUT / "sources.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8"
    )
