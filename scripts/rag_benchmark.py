"""Compare retrieval strategies on an isolated, repeatable knowledge snapshot."""

import argparse
import json
import os
import re
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import httpx

HOLDOUT = (
    ("紫杉存包时间多久", None, None, "", ()),
    ("iPhone 17 Pro Max 刷新率", None, None, "", ()),
    ("预约体验收费吗", "guide", 2, "预约体验免费", ()),
    ("优惠券叠加资格", "guide", 4, "叠加资格请向门店确认", ()),
    ("电池长期存放电量", "reference", 4, "约 50%", ()),
    ("iPhone 16 视频播放时间", "reference", 3, "最长可达 22 小时", ()),
    ("青屿寄存周末几点开放", "青屿寄存说明", 1, "10:30", ()),
    ("这款厚度是多少？", "reference", 2, "5.64 毫米", ("在看 iPhone Air",)),
    ("那退货期限呢？", "reference", 7, "14 个自然日", ("Apple Store 退货政策",)),
    ("iPhone 16e 视频播放多久", None, None, "", ()),
    ("星帆寄存期限多久", None, None, "", ()),
    ("碧汐凭条保存期限多久", None, None, "", ()),
    ("青屿寄存周末开放时间", "青屿寄存说明", 1, "10:30", ()),
    ("门店是否收预约订金", "guide", 2, "预约体验免费", ()),
)


def provider_ranker(client: httpx.Client, usage: list[int | None]) -> Callable:
    from backend.core.model_client import MODEL_KEY, MODEL_URL

    url = urlsplit(MODEL_URL)
    dashscope = url.netloc in {
        "dashscope.aliyuncs.com",
        "dashscope-intl.aliyuncs.com",
    } or re.fullmatch(r"llm-[a-z0-9]+\.[a-z0-9-]+\.maas\.aliyuncs\.com", url.netloc)
    if url.scheme != "https" or not dashscope or not MODEL_KEY:
        raise SystemExit("需要配置 DashScope HTTPS 地址及该服务的密钥")
    endpoint = f"https://{url.netloc}/api/v1/services/rerank/text-rerank/text-rerank"

    def rank(question, passages):
        response = client.post(
            endpoint,
            headers={"Authorization": "Bearer " + MODEL_KEY},
            json=dict(
                model="gte-rerank-v2",
                input=dict(query=question, documents=passages),
                parameters=dict(top_n=len(passages), return_documents=False),
            ),
        )
        response.raise_for_status()
        data = response.json()
        results = sorted(data["output"]["results"], key=lambda row: row["index"])
        if [row["index"] for row in results] != list(range(len(passages))):
            raise ValueError("Incomplete reranker response")
        count = data.get("usage", {}).get("total_tokens")
        usage.append(count if isinstance(count, int) else None)
        return [row["relevance_score"] for row in results]

    return rank


def prepare_suites():
    from backend.core.migrations import migrate
    from backend.core.repository import db
    from backend.knowledge import documents as docs
    from backend.knowledge.evaluation import CASES

    migrate()
    docs.initialize()
    with db.begin() as conn:
        docs.insert(conn, 0, "星帆前台", [(1, "星帆寄存期限为3天。")], seed=True)
        docs.insert(conn, 0, "星帆接待", [(1, "星帆寄存期限为5天。")], seed=True)
        docs.insert(conn, 1, "碧汐凭条", [(1, "碧汐凭条保存期限为5天。")], seed=True)
        key = docs.import_document(
            conn,
            0,
            "青屿寄存说明",
            ["# 青屿寄存\n\n| 日期 | 开放时间 |\n| --- | --- |\n| 周末 | 10:30 |"],
            None,
            source="guide.md",
            local_only=True,
        )
        docs.change_status(conn, 0, key, True)
        docs.insert(
            conn,
            0,
            "星砂寄存",
            [(1, "失效资料星砂寄存凭条有效期为三天。")],
            expiry="2020-01-01",
            seed=True,
        )
        docs.insert(conn, 0, "紫杉存包", [(1, "紫杉存包时间为三天。")], store_scope=1, seed=True)
    corpus = docs.parts_for(0)
    suites = {
        "regression": [(*case, ()) for case in CASES],
        "holdout": [
            (
                q,
                {"reference": docs.REFERENCE, "guide": docs.GUIDE}.get(title, title),
                seq,
                phrase,
                previous,
            )
            for q, title, seq, phrase, previous in HOLDOUT
        ],
    }
    return corpus, suites


def run(args, ranker):
    from backend.core.repository import db
    from backend.knowledge import documents as docs
    from backend.knowledge.evaluation import CASES, evaluate_case, snapshot_id, summarize
    from backend.knowledge.knowledge_search import embed, rewrite

    corpus, suites = prepare_suites()
    variants = {
        "bm25": dict(strategy="bm25", rerank=False),
        "sparse_rrf20": dict(strategy="sparse", rrf_constant=20),
        "sparse_rrf60": dict(strategy="sparse", rrf_constant=60),
        "sparse_no_rerank": dict(strategy="sparse", rerank=False),
    }
    vectors = {}
    usage = []
    indexing_usage = []
    elapsed = 0
    if args.online:
        missing = [part for part in corpus if not docs.stored_vector(part)]
        if missing:
            computed = embed([p["body"] for p in missing], usage=indexing_usage)
            with db.begin() as conn:
                from backend.core.repository import query

                for part, vector in zip(missing, computed, strict=True):
                    docs.save_vector(conn, part["doc"], part, vector)
                    query(conn, "update kb_docs set remote=1 where id=:id", id=part["doc"])
            corpus = docs.parts_for(0)
        questions = list(
            dict.fromkeys(
                rewrite(case[0], list(case[4])) for suite in suites.values() for case in suite
            )
        )
        start = time.monotonic()
        vectors = dict(zip(questions, embed(questions, usage=usage), strict=True))
        elapsed = round((time.monotonic() - start) * 1000, 2)
        variants.update(dense=dict(strategy="dense", rerank=False), hybrid=dict(strategy="hybrid"))
    if ranker:
        variants["cross_encoder"] = dict(
            strategy="hybrid" if args.online else "sparse", semantic_ranker=ranker
        )
    results = {}
    # Warm document tokenization consistently before measuring the strategies.
    for case in (CASES[0], CASES[11]):
        evaluate_case(0, *case, corpus=corpus)
    for name, options in variants.items():
        splits = {}
        for split, suite in suites.items():
            rows = []
            for question, title, seq, phrase, previous in suite:
                expanded = rewrite(question, list(previous))
                rows.append(
                    evaluate_case(
                        0,
                        question,
                        title,
                        seq,
                        phrase,
                        corpus=corpus,
                        previous=previous,
                        vector=vectors.get(expanded),
                        **options,
                    )
                )
            splits[split] = summarize(rows)
        results[name] = splits
    tokens = sum(usage) if all(value is not None for value in usage) else None
    cost = (
        tokens / 1_000_000 * args.embedding_price
        if tokens is not None and args.embedding_price is not None
        else (0 if not args.online else None)
    )
    output = dict(
        corpus=snapshot_id(corpus),
        fragments=len(corpus),
        results=results,
        indexed_fragments=sum(docs.stored_vector(p) is not None for p in corpus),
        indexing_batches=len(indexing_usage),
        indexing_tokens=sum(indexing_usage) if all(v is not None for v in indexing_usage) else None,
        embedding_batches=len(usage),
        embedding_tokens=tokens,
        embedding_ms=elapsed,
        embedding_cost=cost,
        cost_currency=args.currency if args.online or args.provider_rerank else None,
        cross_encoder="gte-rerank-v2" if args.provider_rerank else None,
    )
    db.dispose()
    return output


def main():
    for sid in range(4):
        os.environ.pop(f"SMARTPICK_PARTNER_{sid}",None)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--online",
        action="store_true",
        help="Send synthetic benchmark queries and bundled reference fragments to the configured provider",
    )
    parser.add_argument("--embedding-price", type=float, help="Provider price per million tokens")
    parser.add_argument("--currency", default="CNY")
    parser.add_argument(
        "--provider-rerank",
        action="store_true",
        help="Evaluate DashScope gte-rerank-v2 on the same fixed synthetic and bundled corpus",
    )
    parser.add_argument("--rerank-price", type=float, help="Reranker price per million tokens")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.embedding_price is not None and args.embedding_price < 0:
        parser.error("Embedding price must be nonnegative")
    if args.rerank_price is not None and args.rerank_price < 0:
        parser.error("Rerank price must be nonnegative")
    rerank_usage = []
    with (
        httpx.Client(timeout=10) as client,
        tempfile.TemporaryDirectory(prefix="smartpick-rag-") as temp,
    ):
        os.environ["DATABASE_URL"] = "sqlite:///" + (Path(temp) / "benchmark.db").as_posix()
        ranker = provider_ranker(client, rerank_usage) if args.provider_rerank else None
        try:
            output = run(args, ranker)
        except httpx.HTTPStatusError as exc:
            raise SystemExit(
                f"Benchmark provider returned HTTP {exc.response.status_code}"
            ) from exc
    used = sum(rerank_usage) if all(v is not None for v in rerank_usage) else None
    output["rerank_requests"] = len(rerank_usage)
    output["rerank_tokens"] = used
    output["rerank_cost"] = (
        used / 1_000_000 * args.rerank_price
        if used is not None and args.rerank_price is not None
        else (0 if not args.provider_rerank else None)
    )
    report = json.dumps(output, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(report + "\n", encoding="utf8")
    else:
        print(report)


if __name__ == "__main__":
    main()
