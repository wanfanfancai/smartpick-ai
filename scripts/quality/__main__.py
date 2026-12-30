"""Run with python -m scripts.quality. Configure isolation before importing the app."""

import argparse
import json
import os
import tempfile
from pathlib import Path

from scripts.quality.gate import BASELINE, ROOT, compare, fingerprint, snapshot, sources


def run(online):
    from backend.advisor.agent_state import MODEL
    from backend.core import runtime
    from backend.core.repository import db, rows
    from backend.knowledge.documents import EMBED_MODEL
    from backend.knowledge.evaluation import evaluate_case, snapshot_id, summarize
    from scripts.quality.agent import evaluate
    from scripts.quality.cases import MULTI_TOOLS, TASKS
    from scripts.rag_benchmark import prepare_suites

    try:
        if online:
            from backend.core.metering import Policy

            try:
                policy = Policy.model_validate_json(os.environ["SMARTPICK_AI_POLICY"])
                limit = policy.daily["0"]
                if not 0 < limit <= 10**17 or any(
                    policy.models[m].reserve > limit for m in (MODEL, EMBED_MODEL)
                ):
                    raise ValueError
            except (ValueError, KeyError):
                raise SystemExit(
                    "Invalid evaluation policy: configure merchant 0 and both model rates"
                ) from None
        agent = evaluate(online)
        corpus, suites = prepare_suites()
        rag = {}
        for split, suite in suites.items():
            results = []
            for question, title, seq, phrase, previous in suite:
                limit = runtime.Budget(15)
                limit.merchant = 0
                token = runtime.current.set(limit)
                try:
                    results.append(
                        evaluate_case(
                            0,
                            question,
                            title,
                            seq,
                            phrase,
                            previous=previous,
                            corpus=corpus,
                            live=online,
                        )
                    )
                finally:
                    runtime.current.reset(token)
            rag[split] = summarize(results)
            if online:
                rag[split]["mode"] = "在线请求，逐题记录实际模式"
        with db.connect() as conn:
            usage = rows(
                conn,
                """select model,kind,tariff,status,count(*) as calls,
                count(*)-count(cost) as unknown_cost,sum(cost) as known_nano,
                sum(input_tokens) as uncached,sum(cached_tokens) as cached,sum(output_tokens) as output
                from ai_calls group by model,kind,tariff,status""",
            )
            allowed = {
                r["id"]
                for r in rows(
                    conn, "select id from kb_docs where tenant=0 and store_scope in (-1,0)"
                )
            }
        forbidden = {"碧汐凭条", "紫杉存包", "星砂寄存"}
        scope_ok = all(p["doc"] in allowed and p["title"] not in forbidden for p in corpus)
        versions = dict(
            samples=fingerprint([TASKS, MULTI_TOOLS, suites]),
            prompt=sources("advisor/planning.py", "advisor/advice.py", "knowledge/knowledge.py"),
            index=sources("knowledge/knowledge_search.py", "knowledge/documents.py"),
            corpus=snapshot_id(corpus),
            model=MODEL if online else "local-rules",
            planner=sources(
                "advisor/advisor.py", "advisor/guide.py", "advisor/tools.py", "visits/booking.py"
            ),
            embedding=EMBED_MODEL if online else "disabled",
            scoring=sources("knowledge/evaluation.py"),
        )
        return dict(
            mode="online" if online else "offline",
            versions=versions,
            agent=agent,
            rag=rag,
            usage=usage,
            scope_ok=scope_ok,
        )
    finally:
        db.dispose()


def main():
    for sid in range(4):
        os.environ.pop(f"SMARTPICK_PARTNER_{sid}",None)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--online", action="store_true", help="Allow paid model calls for synthetic cases"
    )
    args = parser.parse_args()
    mode = "online" if args.online else "offline"
    for key in (
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
        "LANGCHAIN_TRACING_V2",
        "LANGSMITH_TRACING",
        "SMARTPICK_PUBLIC_ORIGIN",
        "SMARTPICK_SECURE_COOKIES",
    ):
        os.environ.pop(key, None)
    os.environ.update(
        SMARTPICK_VISITOR_RPM="2000", SMARTPICK_MERCHANT_RPM="10000", SMARTPICK_DEMO_AUTH="0"
    )
    if args.online:
        if not (os.getenv("SMARTPICK_KEY") or os.getenv("DASHSCOPE_API_KEY")) or not os.getenv(
            "SMARTPICK_AI_POLICY"
        ):
            parser.error("online requires model credentials and SMARTPICK_AI_POLICY")
    else:
        for key in ("SMARTPICK_KEY", "DASHSCOPE_API_KEY", "SMARTPICK_AI_POLICY"):
            os.environ.pop(key, None)
    with tempfile.TemporaryDirectory(prefix="smartpick-quality-") as tmp:
        os.environ["DATABASE_URL"] = "sqlite:///" + (Path(tmp) / "quality.db").as_posix()
        report = run(args.online)
    folder = ROOT / "var" / "quality" / mode
    folder.mkdir(parents=True, exist_ok=True)

    def save(name, value):
        (folder / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", "utf8")

    save("report.json", report)
    save("snapshot.json", snapshot(report))
    diff = compare(report, json.loads(BASELINE.read_text("utf8")))
    save("diff.json", diff)
    print(
        json.dumps(
            dict(
                mode=mode,
                passed=diff["passed"],
                failures=diff["failures"],
                metrics=snapshot(report)["metrics"],
            ),
            ensure_ascii=False,
        )
    )
    return int(not diff["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
