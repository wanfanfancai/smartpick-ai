"""Small-corpus hybrid retrieval. Filter by merchant and publication status before ranking."""

import math
import re
from collections import Counter
from collections.abc import Callable
from functools import lru_cache
from typing import Literal

import httpx

from backend.core.model_client import MODEL_KEY, provider_post
from backend.core.runtime import operation
from backend.knowledge.documents import (
    DIMENSIONS,
    EMBED_MODEL,
    GUIDE,
    REFERENCE,
    parts_for,
    stored_vector,
    valid_vector,
)
from backend.knowledge.policies import POLICIES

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


def embed(texts: list[str], *, usage: list[int | None] | None = None) -> list[list[float]]:
    if not MODEL_KEY:
        raise ValueError("no provider")
    vectors = []
    for start in range(0, len(texts), 8):
        batch = texts[start : start + 8]
        response = provider_post(
            "/embeddings",
            headers={"Authorization": "Bearer " + MODEL_KEY},
            json={"model": EMBED_MODEL, "input": batch, "dimensions": DIMENSIONS},
        )
        response.raise_for_status()
        payload = response.json()
        if usage is not None:
            tokens_used = payload.get("usage", {}).get("total_tokens")
            usage.append(tokens_used if isinstance(tokens_used, int) else None)
        data = sorted(payload["data"], key=lambda x: x["index"])
        if [x["index"] for x in data] != list(range(len(batch))):
            raise ValueError("incomplete embedding batch")
        for row in data:
            v = row["embedding"]
            if not valid_vector(v):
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
def terms(title: str, seq: int, body: str, section: str = "") -> Counter:
    if title == GUIDE and 1 <= seq <= len(POLICIES):
        body += " " + " ".join(POLICIES[seq - 1][1])
    return tokens(("" if title == REFERENCE else title + " ") + section + " " + body)


def vector_similarity(a, b):
    numerator = sum(x * y for x, y in zip(a, b, strict=True))
    return numerator / (math.sqrt(sum(x * x for x in a) * sum(y * y for y in b)) or 1)


MODEL_PATTERN = re.compile(
    r"(?:iphone|苹果)\s*(17\s*pro\s*max|17\s*pro|17|16e|16|air)(?![\da-z])", re.I
)
OFFICIAL = re.compile(r"官网|直营|apple\s*store|官方", re.I)
DEALER = re.compile(r"经销商|授权门店|本店|体验店")
FOLLOWUP = re.compile(r"那|这款|它|刚才|这个|前面")
SPEC = re.compile(r"刷新率|视频播放|厚度|重量|芯片|屏幕尺寸|防尘|抗水")
Strategy = Literal["bm25", "dense", "hybrid", "sparse"]
GENERIC_DOCUMENT_TERMS = {
    "寄存",
    "凭条",
    "保存",
    "存期",
    "期限",
    "有效",
    "效期",
    "开放",
    "放时",
    "说明",
    "资料",
    "流程",
}


def rewrite(question: str, previous: list[str]) -> str:
    if not FOLLOWUP.search(question) or not knowledge_intent(question):
        return question
    if SPEC.search(normalize(question)) and not MODEL_PATTERN.search(question):
        for earlier in reversed(previous[-2:]):
            models = {model.lower() for model in MODEL_PATTERN.findall(earlier)}
            if len(models) == 1:
                return f"iPhone {next(iter(models))} {question}"
            if len(models) > 1:
                break
            if not FOLLOWUP.search(earlier):
                break
    if re.search("退货|保修|退款|退换", question) and not (
        OFFICIAL.search(question) or DEALER.search(question)
    ):
        last = previous[-1] if previous else ""
        if OFFICIAL.search(last) and not DEALER.search(last):
            return "Apple Store " + question
        if DEALER.search(last):
            return "授权经销商 " + question
    return question


def channel_for(question: str) -> str:
    return "official" if OFFICIAL.search(question) and not DEALER.search(question) else "dealer"


MEASURE = re.compile(
    r"^([^\d。！？|｜]{3,50}?)(?:为|是|：|:|\s)\s*(\d+(?:\.\d+)?)\s*(个自然日|工作日|小时|分钟|毫米|天|元|个月|Hz|GB)\s*$",
    re.I,
)


def has_conflict(hits: list[dict], question: str) -> bool:
    facts = {}
    q = normalize(question)
    for hit in hits:
        for line in re.split(r"[。！？；\n]", hit["body"]):
            match = MEASURE.fullmatch(line.strip())
            if not match:
                continue
            label = normalize(match[1])
            if label not in q:
                continue
            key = (label, match[3].lower())
            existing = facts.setdefault(key, (float(match[2]), hit["doc"]))
            if existing[0] != float(match[2]) and existing[1] != hit["doc"]:
                return True
    return False


@operation("rag.search")
def search(
    store_id: int,
    question: str,
    live: bool = False,
    *,
    corpus: list[dict] | None = None,
    strategy: Strategy = "hybrid",
    rrf_constant: int = 20,
    rerank: bool = True,
    vector: list[float] | None = None,
    semantic_ranker: Callable | None = None,
) -> dict:
    channel = channel_for(question)
    if corpus is None:
        corpus = parts_for(store_id, channel=channel)
    else:
        corpus = [part for part in corpus if part["channel"] in ("all", channel)]
    q = tokens(question)
    result = {"hits": [], "mode": "BM25 + TF-IDF · RRF · 规则重排", "conflict": False}
    if not corpus or not q:
        return result
    if (
        FOLLOWUP.search(question)
        and SPEC.search(normalize(question))
        and not MODEL_PATTERN.search(question)
    ):
        return result
    encoded = [terms(p["title"], p["seq"], p["body"], p["section"]) for p in corpus]
    count = len(encoded)
    df = Counter(token for vec in encoded for token in vec)
    idf = {k: math.log(1 + (count - n + 0.5) / (n + 0.5)) for k, n in df.items()}
    mean = max(1, sum(sum(v.values()) for v in encoded) / count)
    dense = {}
    if (live or vector is not None) and strategy in ("dense", "hybrid"):
        stored = {i: v for i, p in enumerate(corpus) if (v := stored_vector(p))}
        if stored:
            try:
                supplied = vector if vector is not None else embed([question])[0]
                dense = {i: vector_similarity(supplied, v) for i, v in stored.items()}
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
    rankers = {
        "bm25": (bm,),
        "dense": (dense,),
        "hybrid": (bm, cosine, dense),
        "sparse": (bm, cosine),
    }
    if strategy != "hybrid":
        result["mode"] = {"bm25": "BM25", "dense": "向量", "sparse": "BM25 + TF-IDF"}[strategy]
    for scores in rankers[strategy]:
        for position, i in enumerate(sorted(scores, key=scores.get, reverse=True)[:12]):
            if scores[i] > 0:
                fused[i] += 1 / (rrf_constant + position)
    candidates = []
    asked = re.search(r"(?:iphone|苹果)?(1[0-9](?:promax|pro|e)?|air)(?!\d)", normalize(question))
    official = channel == "official"
    specs = asked and SPEC.search(normalize(question))
    for i, rrf in fused.items():
        p = corpus[i]
        reference = p["title"] == REFERENCE
        raw = p["body"].split("资料来源")[0]
        content = raw
        if specs and not reference:
            # A matching product model must appear in the document or heading.
            models = MODEL_PATTERN.findall(p["section"] + " " + p["title"] + " " + raw)
            if asked[1] not in {normalize(model) for model in models}:
                continue
        if specs and reference and p["page"] > 3:
            continue
        if reference:
            content = "\n".join(raw.splitlines()[1:2] + raw.splitlines()[3:])
            if p["page"] == 7 and (not official or not re.search("退货|退换|退款", question)):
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
        if not reference and p["title"] != GUIDE:
            specific = overlap - GENERIC_DOCUMENT_TERMS
            if not any(not term.isdigit() for term in specific):
                continue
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
        score = rrf
        if rerank:
            if strategy in ("bm25", "hybrid", "sparse"):
                score += cosine[i]
            if strategy in ("dense", "hybrid"):
                score += 0.6 * max(dense.get(i, 0), 0)
            score += 0.5 * coverage
        if p["title"] == GUIDE and any(k in question for k in POLICIES[p["seq"] - 1][1]):
            score += 0.65
        if reference and p["page"] == 7 and official:
            score += 1
        if not reference and p["title"] != GUIDE and normalize(p["title"]) in normalize(question):
            score += 0.5
        if rerank and score < 0.16:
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
                section=p["section"],
                parent_seq=p["parent_seq"],
                source_file=p["source"],
                channel=p["channel"],
                store_scope=p["store_scope"],
                score=round(score, 4),
                url=url[0] if url else None,
                remote=bool(p["remote"]),
            )
        )
    ranked = sorted(candidates, key=lambda r: (-r["score"], r["title"], r["seq"], r["doc"]))
    unique = []
    seen = set()
    for hit in ranked:
        fingerprint = " ".join(hit["body"].casefold().split())
        if not fingerprint or fingerprint in seen:
            continue
        seen.add(fingerprint)
        unique.append(hit)
    result["conflict"] = has_conflict(unique[:6], question)
    if semantic_ranker and unique:
        shortlist = unique[:8]
        scores = semantic_ranker(question, [hit["body"] for hit in shortlist])
        if len(scores) != len(shortlist) or not all(math.isfinite(score) for score in scores):
            raise ValueError("Invalid semantic ranking scores")
        unique = [
            hit for _, hit in sorted(zip(scores, shortlist, strict=True), key=lambda pair: -pair[0])
        ]
        result["mode"] += " · Cross-Encoder"
    if unique:
        top = unique[0]
        result["hits"] = [top]
        parents = {(top["doc"], top["parent_seq"] or top["seq"])}
        for hit in unique[1:]:
            parent = (hit["doc"], hit["parent_seq"] or hit["seq"])
            if parent in parents or (not semantic_ranker and hit["score"] < top["score"] * 0.40):
                continue
            result["hits"].append(hit)
            parents.add(parent)
            if len(result["hits"]) == 3:
                break
    return result
