"""Offline gate tests use injected regressions and no provider credentials."""

import json
import math

import pytest

from backend.knowledge import evaluation
from scripts.quality import __main__ as runner
from scripts.quality.gate import compare, snapshot


@pytest.fixture
def sample():
    return dict(
        mode="offline",
        scope_ok=True,
        versions={"samples": "v1"},
        agent=dict(
            completion=1,
            tool_accuracy=1,
            argument_accuracy=1,
            models=[],
            cases=[dict(task="booking", ok=True, violations=[])],
        ),
        rag={"holdout": evaluation.summarize([])},
    )


@pytest.mark.parametrize("violation", ["duplicate", "unauthorized_write", "permission_or_resume"])
def test_block_even_with_perfect_scores(sample, violation):
    baseline = snapshot(sample)
    sample["agent"]["cases"][0]["violations"].append(violation)
    assert compare(sample, baseline)["failures"] == ["booking/" + violation]


def test_cli_returns_nonzero_and_records_regressions(sample, tmp_path, monkeypatch):
    baseline = tmp_path / "reference.json"
    baseline.write_text(json.dumps(snapshot(sample)), "utf8")
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "BASELINE", baseline)
    monkeypatch.setattr("sys.argv", ["quality"])
    monkeypatch.setattr(runner, "run", lambda online: sample)
    monkeypatch.setattr(runner.os, "environ", dict(runner.os.environ))
    assert runner.main() == 0
    sample["agent"]["tool_accuracy"] = 0.9
    sample["agent"]["cases"][0]["ok"] = False
    sample["scope_ok"] = False
    assert runner.main() == 1
    diff = json.loads((tmp_path / "var/quality/offline/diff.json").read_text("utf8"))
    assert diff["changes"]["metrics"]["tool_accuracy"] == [1, 0.9]
    assert {
        "foreign_or_inactive_document",
        "metric/tool_accuracy",
        "regression/agent/booking",
    } <= set(diff["failures"])


def test_rank_five_and_unsupported_claim(monkeypatch):
    hits = [dict(title="manual", seq=i, doc="x", body="correct") for i in range(1, 6)]

    def search(*args, **kw):
        assert kw["top_k"] == 5
        return dict(hits=hits, conflict=False)

    monkeypatch.setattr(evaluation, "search", search)
    monkeypatch.setattr(
        evaluation,
        "extract_answer",
        lambda *a, **kw: dict(answer="correct but invented", citation=hits[0], mode="local"),
    )
    row = evaluation.evaluate_case(0, "sample", "manual", 5, "correct", corpus=[{"doc": "x"}])
    assert not row["retrieved"] and row["recall5"]
    assert row["precision5"] == row["reciprocal_rank"] == 0.2
    assert row["ndcg5"] == pytest.approx(1 / math.log2(6))
    assert row["hallucination"] and not row["faithful"] and not row["grounded"]
    assert evaluation.summarize([row])["refusal"] is None


def test_online_requires_explicit_budget(monkeypatch):
    monkeypatch.setattr(runner.os, "environ", {"SMARTPICK_KEY": "synthetic"})
    monkeypatch.setattr("sys.argv", ["quality", "--online"])
    with pytest.raises(SystemExit) as exc:
        runner.main()
    assert exc.value.code == 2
