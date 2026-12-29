"""Model contract tests run without network access or credentials."""

import httpx
import pytest

from backend.advisor import guide


def test_explicit_budget_removal(monkeypatch):
    def complete(**options):
        return {
            "choices": [{"message": {"content": '{"budget":0,"focus":"性价比"}'}}],
            "usage": {"total_tokens": 42},
        }

    monkeypatch.setattr("backend.core.model_client.MODEL_KEY", "fake")
    monkeypatch.setattr("backend.core.model_client.complete", complete)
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

    monkeypatch.setattr("backend.core.model_client.MODEL_KEY", "fake")
    monkeypatch.setattr("backend.core.model_client.complete", fail)
    result = guide.extract({"live": True, "text": "预算6000，256GB，拍照"})
    assert result["needs"] == {"budget": 6000, "capacity": 256, "focus": "拍照"}
    assert "本地规则" in result["mode"]


def test_gateway_routes_and_authenticates_all_model_requests(monkeypatch):
    from backend.core import model_client

    paths = []

    def handle(request):
        assert request.headers["authorization"] == "Bearer offline"
        paths.append(request.url.path)
        if len(paths) == 3:
            return httpx.Response(
                200, text='data: {"choices":[{"delta":{"content":"ok"}}]}\ndata: [DONE]\n'
            )
        return httpx.Response(200, json={"usage": {"total_tokens": 3}, "data": []})

    monkeypatch.setattr(model_client, "MODEL_URL", "https://offline.test/v1/")
    monkeypatch.setattr(model_client, "MODEL_KEY", "offline")
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        monkeypatch.setattr(model_client, "_client", client)
        assert model_client.complete(json={"model": "chat"})["usage"]["total_tokens"] == 3
        assert model_client.embeddings(json={"model": "vector"})["data"] == []
        assert list(model_client.stream({"model": "chat"})) == ["ok"]
    assert paths == ["/v1/chat/completions", "/v1/embeddings", "/v1/chat/completions"]
