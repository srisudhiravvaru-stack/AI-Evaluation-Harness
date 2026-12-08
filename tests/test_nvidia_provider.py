from __future__ import annotations

import json

import pytest

from harness import config, providers


class FakeResponse:
    status_code = 200
    is_error = False

    def json(self):
        return {
            "choices": [{"message": {"content": "The refund is being processed."}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 31, "completion_tokens": 9, "total_tokens": 40},
        }


class FakeClient:
    def __init__(self, *args, **kwargs):
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return FakeResponse()


def test_nvidia_api_key_lookup(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "test-nvidia-key")
    assert config.api_key_for("nvidia") == "test-nvidia-key"


def test_nvidia_api_key_missing_is_actionable(monkeypatch):
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    with pytest.raises(ValueError, match="Missing NVIDIA_API_KEY"):
        config.api_key_for("nvidia")


def test_nvidia_candidate_provider_is_allowed(tmp_path, monkeypatch):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "evaluation_policy.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setenv("MODEL_A_PROVIDER", "gemini")
    monkeypatch.setenv("MODEL_A_NAME", "gemini-candidate-test")
    monkeypatch.setenv("MODEL_B_PROVIDER", "nvidia")
    monkeypatch.setenv("MODEL_B_NAME", "nvidia-test-model")
    monkeypatch.setenv("JUDGE_PROVIDER", "gemini")
    monkeypatch.setenv("JUDGE_MODEL", "gemini-judge-test")
    settings = config.load_settings()
    assert settings["models"][1].provider == "nvidia"
    assert settings["models"][1].model == "nvidia-test-model"
    assert settings["judge_provider"] == "gemini"


def test_nvidia_dispatch_uses_openai_compatible_endpoint(monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(providers.httpx, "Client", lambda *a, **k: fake)
    monkeypatch.setattr(providers, "_pace_provider", lambda provider: None)
    result = providers.call_text_with_metadata(
        "nvidia", "nvidia/test-model", "test-nvidia-key", "Be accurate.", "Where is my refund?",
        temperature=0.0, timeout=5.0, max_output_tokens=123,
    )
    assert result.text == "The refund is being processed."
    assert result.input_tokens == 31
    assert result.output_tokens == 9
    assert result.total_tokens == 40
    method, url, kwargs = fake.calls[0]
    assert method == "POST"
    assert url == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert kwargs["headers"]["Authorization"] == "Bearer test-nvidia-key"
    assert kwargs["json"]["model"] == "nvidia/test-model"
    assert kwargs["json"]["max_tokens"] == 123
    assert kwargs["json"]["chat_template_kwargs"]["enable_thinking"] is False
    assert "max_completion_tokens" not in kwargs["json"]
    assert kwargs["json"]["messages"][0]["role"] == "system"


def test_nvidia_dispatch_rejects_empty_model_content(monkeypatch):
    class EmptyResponse(FakeResponse):
        def json(self):
            return {"choices": [{"message": {"content": ""}, "finish_reason": "stop"}]}

    class EmptyClient(FakeClient):
        def request(self, method, url, **kwargs):
            class R(EmptyResponse):
                pass
            return R()

    monkeypatch.setattr(providers.httpx, "Client", lambda *a, **k: EmptyClient())
    monkeypatch.setattr(providers, "_pace_provider", lambda provider: None)
    with pytest.raises(RuntimeError, match="Nvidia response contained no message text"):
        providers.call_text_with_metadata("nvidia", "nvidia/test-model", "k", "s", "u")
