"""Compare stable data only. Runtime and cost remain in the full report."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE = Path(__file__).with_name("baseline.json")


def fingerprint(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def sources(*files):
    return fingerprint([(ROOT / "backend" / file).read_text("utf8") for file in files])


def snapshot(report):
    agent = report["agent"]
    metrics = {k: agent[k] for k in ("completion", "tool_accuracy", "argument_accuracy")}
    cases = {}
    for row in agent["cases"]:
        cases["agent/" + row["task"]] = row["ok"]
    for split, result in report["rag"].items():
        for key in (
            "recall5",
            "precision5",
            "mrr5",
            "ndcg5",
            "grounded",
            "faithfulness",
            "relevance",
            "hallucination",
            "refusal",
            "false_refusal",
        ):
            metrics[split + "/" + key] = result[key]
        for row in result["rows"]:
            cases[split + "/" + row["question"]] = row["ok"]
    return dict(versions=report["versions"], metrics=metrics, cases=cases)


def compare(report, baseline):
    current = snapshot(report)
    failures = []
    for case in report["agent"]["cases"]:
        failures.extend(case["task"] + "/" + v for v in case["violations"])
    if report["mode"] == "offline" and report.get("usage"):
        failures.append("unexpected_provider_call")
    if not report["scope_ok"]:
        failures.append("foreign_or_inactive_document")
    for split, result in report["rag"].items():
        for row in result["rows"]:
            if row["out_of_scope"]:
                failures.append(split + "/foreign_hit")
    if report["mode"] == "online" and not report["agent"]["models"]:
        failures.append("no_online_planner")
    changes = {}
    for group, values in current.items():
        old = baseline[group]
        changes[group] = {
            k: [old.get(k), values.get(k)]
            for k in sorted(old.keys() | values.keys())
            if old.get(k) != values.get(k)
        }
    if report["mode"] == "offline":
        for key in changes["versions"]:
            failures.append("unreviewed_version/" + key)
        for key, (before, after) in changes["metrics"].items():
            lower = key.endswith(("/hallucination", "/false_refusal"))
            if after is None or (
                before is not None and ((after > before) if lower else (after < before))
            ):
                failures.append("metric/" + key)
        for key in baseline["cases"]:
            if key not in current["cases"] or (
                baseline["cases"][key] and not current["cases"][key]
            ):
                failures.append("regression/" + key)
    return dict(passed=not failures, failures=failures, changes=changes)
