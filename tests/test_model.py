"""Model contract tests run without network access or credentials."""

import httpx
import pytest

from backend.advisor import guide


def test_explicit_budget_removal(monkeypatch):
    def complete(**options):
        return httpx.Response(
            200,
            request=httpx.Request("POST", "https://example.test"),
            json={
                "choices": [{"message": {"content": '{"budget":0,"focus":"性价比"}'}}],
                "usage": {"total_tokens": 42},
            },
        )

    monkeypatch.setattr(guide, "MODEL_KEY", "fake")
    monkeypatch.setattr(guide, "_complete", complete)
    result = guide.extract(
        {"live": True, "prior": {"budget": 6000, "capacity": 256}, "text": "预算不限，越便宜越好"}
    )
    assert result["needs"] == {"capacity": 256, "focus": "性价比"}
    assert result["usage"] == 42


@pytest.mark.parametrize(
    "failure",
    [httpx.ConnectError("offline"), httpx.ReadTimeout("timeout"), ValueError("invalid output")],
)
def test_model_failure_preserves_rules(monkeypatch, failure):
    def fail(**options):
        raise failure

    monkeypatch.setattr(guide, "MODEL_KEY", "fake")
    monkeypatch.setattr(guide, "_complete", fail)
    result = guide.extract({"live": True, "text": "预算6000，256GB，拍照"})
    assert result["needs"] == {"budget": 6000, "capacity": 256, "focus": "拍照"}
    assert "本地规则" in result["mode"]
