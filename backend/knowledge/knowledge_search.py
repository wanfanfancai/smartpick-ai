"""Small-corpus hybrid retrieval. Filter by merchant and publication status before ranking."""

import json
import math
import re
from collections import Counter
from functools import lru_cache

import httpx

from backend.core.model_client import MODEL_KEY, provider_post
from backend.core.runtime import operation
from backend.knowledge.documents import GUIDE, REFERENCE, parts_for
from backend.knowledge.policies import POLICIES

EMBED_MODEL = "qwen3.7-text-embedding-flash"
REMOTE_ERRORS = (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError, AttributeError)
NO_ANSWER = "当前有效资料没有足够依据，请向门店确认。"
ALIASES = {
    "更改时间": "改期",
    "调整时间": "改期",
    "改时间": "改期",
    "改约": "改期",
    "取消订单": "取消预约",
    "订金": "定金",
    "留货": "锁库存",
    "以旧换新": "折抵",
    "换购": "折抵",
    "多重": "重量",
    "多厚": "厚度",
    "多长时间": "多久",
    "多大": "尺寸",
    "搬家": "迁移",
    "转移": "迁移",
    "通讯录": "联系人",
    "换手机": "换机",
    "电池寿命": "电池老化",
    "退货时间": "退货期限",
    "多少天": "期限",
    "安卓机": "安卓",
    "防水": "抗水",
}
INTENT = re.compile(
    "查资料|查文档|政策|指南|规则|说明|条款|知识库|凭证|发票|售后|存放|保养|充电|迁移|转移|通讯录|联系人|省电|电池老化|退款|退货|保修|转到|低电量|播放|厚度|多厚|多重|重量|刷新率|防水|抗水|防尘|芯片|屏幕尺寸|支持什么|需要什么|怎么操作|怎么办理|如何办理|改约|营业时间|有效期|定金|订金|寄存"
)


def knowledge_intent(text: str) -> bool:
    return bool(INTENT.search(text))


def embed(texts: list[str]) -> list[list[float]]:
    if not MODEL_KEY:
        raise ValueError("no provider")
    vectors = []
    for start in range(0, len(texts), 8):
        batch = texts[start : start + 8]
        response = provider_post(
            "/embeddings",
            headers={"Authorization": "Bearer " + MODEL_KEY},
            json={"model": EMBED_MODEL, "input": batch, "dimensions": 256},
        )
        response.raise_for_status()
        data = sorted(response.json()["data"], key=lambda x: x["index"])
        if [x["index"] for x in data] != list(range(len(batch))):
            raise ValueError("incomplete embedding batch")
        for row in data:
            v = row["embedding"]
            if len(v) != 256 or not all(math.isfinite(x) for x in v):
                raise ValueError("invalid embedding")
            vectors.append(v)
    return vectors


def normalize(text: str) -> str:
    text = text.lower()
    for term, canonical in ALIASES.items():
        text = text.replace(term, canonical)
    return re.sub(r"[^\da-z\u4e00-\u9fff]", "", text)


def tokens(text: str) -> Counter:
    result = Counter()
    for group in re.findall(r"[a-z]+|\d+|[\u4e00-\u9fff]+", normalize(text)):
        if group.isascii():
            result[group] += 1
        else:
            result.update(group[i : i + 2] for i in range(len(group) - 1))
    return result


@lru_cache(maxsize=512)
def terms(title: str, seq: int, body: str) -> Counter:
    if title == GUIDE and 1 <= seq <= len(POLICIES):
        body += " " + " ".join(POLICIES[seq - 1][1])
    return tokens(("" if title == REFERENCE else title + " ") + body)


def vector_similarity(a, b):
    numerator = sum(x * y for x, y in zip(a, b, strict=True))
    return numerator / (math.sqrt(sum(x * x for x in a) * sum(y * y for y in b)) or 1)


@operation("rag.search")
def search(store_id: int, question: str, live: bool = False) -> dict:
    corpus = parts_for(store_id)
    q = tokens(question)
    result = {"hits": [], "mode": "BM25 + TF-IDF · RRF · 规则重排"}
    if not corpus or not q:
        return result
    encoded = [terms(p["title"], p["seq"], p["body"]) for p in corpus]
    count = len(encoded)
    df = Counter(token for vec in encoded for token in vec)
    idf = {k: math.log(1 + (count - n + 0.5) / (n + 0.5)) for k, n in df.items()}
    mean = max(1, sum(sum(v.values()) for v in encoded) / count)
    dense = {}
    if live and any(p["embedding"] for p in corpus):
        try:
            vec = embed([question])[0]
            dense = {
                i: vector_similarity(vec, json.loads(p["embedding"]))
                for i, p in enumerate(corpus)
                if p["embedding"]
            }
            result["mode"] = "BM25 + Qwen 向量 + TF-IDF · RRF · 规则重排"
        except REMOTE_ERRORS:
            result["mode"] += "（向量服务降级）"
    bm, cosine = {}, {}
    norm = math.sqrt(sum((v * idf.get(k, 0)) ** 2 for k, v in q.items())) or 1
    for i, v in enumerate(encoded):
        length = sum(v.values()) / mean
        common = v.keys() & q.keys()
        bm[i] = sum(idf[t] * v[t] * 2.2 / (v[t] + 1.2 * (0.25 + 0.75 * length)) for t in common)
        cosine[i] = sum(v[t] * q[t] * idf[t] ** 2 for t in common) / (
            norm * (math.sqrt(sum((idf[t] * freq) ** 2 for t, freq in v.items())) or 1)
        )
    fused = Counter()
    for scores in (bm, cosine, dense):
        for position, i in enumerate(sorted(scores, key=scores.get, reverse=True)[:12]):
            if scores[i] > 0:
                fused[i] += 1 / (20 + position)
    candidates = []
    asked = re.search(r"(?:iphone|苹果)?(1[0-9](?:promax|pro|e)?|air)(?!\d)", normalize(question))
    official = bool(re.search("官网|直营|apple ?store|官方", question, re.I))
    specs = asked and re.search(
        "刷新率|视频播放|厚度|重量|芯片|屏幕尺寸|防尘|抗水", normalize(question)
    )
    for i, rrf in fused.items():
        p = corpus[i]
        reference = p["title"] == REFERENCE
        raw = p["body"].split("资料来源")[0]
        content = raw
        if specs and reference and p["page"] > 3:
            continue
        if reference:
            content = "\n".join(raw.splitlines()[1:2] + raw.splitlines()[3:])
            if p["page"] == 7 and not official:
                continue
            if p["page"] <= 3 and asked:
                expected = {1: "17", 2: "air", 3: "16"}[p["page"]]
                if asked[1] != expected:
                    continue
        overlap = (q.keys() & encoded[i].keys()) - {
            "iphone",
            "apple",
            "如何",
            "可以",
            "什么",
            "怎么",
            "支持",
            "有没",
            "没有",
            "哪个",
            "期限",
            "资料",
            "多少",
            "多长",
            "多久",
            "时间",
            "价格",
            "问题",
            "是多",
            "吗",
            "能否",
            "需要",
            "门店",
            "是否",
            "手机",
            "能不",
            "不能",
            "时候",
            "请问",
            "预约",
            "规则",
            "政策",
        }
        if not any(not term.isdigit() for term in overlap):
            if not (p["title"] == GUIDE and any(k in question for k in POLICIES[p["seq"] - 1][1])):
                continue
        if (
            asked
            and reference
            and p["page"] <= 3
            and not any(t not in {"air", "屏幕"} for t in overlap)
        ):
            continue
        coverage = len(overlap) / max(1, len(q))
        score = rrf + cosine[i] + 0.5 * coverage + 0.6 * max(dense.get(i, 0), 0)
        if p["title"] == GUIDE and any(k in question for k in POLICIES[p["seq"] - 1][1]):
            score += 0.65
        if reference and p["page"] == 7 and official:
            score += 1
        if not reference and p["title"] != GUIDE and normalize(p["title"]) in normalize(question):
            score += 0.5
        if score < 0.16:
            continue
        url = (
            re.search(r"https://www\.apple\.com\.cn/[a-z0-9/-]+", p["body"]) if reference else None
        )
        candidates.append(
            dict(
                title=p["title"],
                page=p["page"],
                version=p["version"],
                doc=p["doc"],
                seq=p["seq"],
                body=content.strip(),
                score=round(score, 4),
                url=url[0] if url else None,
                remote=bool(p["remote"]),
            )
        )
    result["hits"] = sorted(candidates, key=lambda r: r["score"], reverse=True)[:3]
    return result
