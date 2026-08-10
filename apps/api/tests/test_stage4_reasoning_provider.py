from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
import httpx

from yieldbridge_api.reasoning import (
    GeminiAdapter,
    OfficialGoogleGenAIClient,
    ProviderQuotaExceeded,
    ProviderTimeout,
    ProviderUnsupportedModel,
    ReasoningOutput,
    ReasoningService,
    ReasoningSettings,
    StructuredProviderResponse,
    deterministic_reasoning,
)
from test_stage4_reasoning_contracts import incident_brief


class MockGeminiClient:
    def __init__(self, responses: list[object]) -> None:
        self.responses = list(responses)
        self.calls = 0
        self.requests: list[dict[str, Any]] = []

    def generate_structured(
        self,
        *,
        model: str,
        incident_brief_json: str,
        response_schema: type[ReasoningOutput],
        timeout_seconds: float,
    ) -> str | dict[str, Any]:
        self.calls += 1
        assert response_schema is ReasoningOutput
        self.requests.append(json.loads(incident_brief_json))
        result = self.responses.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result  # type: ignore[return-value]


def gemini_output() -> dict[str, object]:
    raw = deterministic_reasoning(incident_brief()).model_dump(mode="json")
    raw["analysis_mode"] = "gemini_assisted"
    raw["provider"] = "gemini"
    raw["provider_model"] = "gemini-test"
    return raw


def service(client: MockGeminiClient, **overrides: object) -> ReasoningService:
    values: dict[str, object] = {
        "gemini_enabled": True,
        "gemini_model": "gemini-test",
        "timeout_seconds": 1.0,
        "gemini_max_attempts": 1,
        "max_call_cycles_per_evidence": 1,
        "cache_entries": 8,
    }
    values.update(overrides)
    settings = ReasoningSettings(**values)  # type: ignore[arg-type]
    return ReasoningService(
        settings=settings,
        gemini=GeminiAdapter(client=client, model="gemini-test", timeout_seconds=1.0),
    )


def test_disabled_is_default_and_needs_no_client_key_or_network() -> None:
    settings = ReasoningSettings()
    run = ReasoningService(settings=settings).analyze(incident_brief())
    assert settings.gemini_enabled is False
    assert run.analysis.analysis_mode == "deterministic"
    assert run.analysis.provider == "deterministic"
    assert run.provider_calls == 0
    assert run.fallback_reason is None


def test_valid_mocked_gemini_uses_same_exact_contract() -> None:
    client = MockGeminiClient([gemini_output()])
    run = service(client).analyze(incident_brief())
    assert run.analysis.analysis_mode == "gemini_assisted"
    assert run.analysis.provider == "gemini"
    assert run.analysis.provider_model == "gemini-test"
    assert run.fallback_reason is None
    assert set(run.analysis.model_dump()) == set(
        ReasoningService(ReasoningSettings()).analyze(incident_brief()).analysis.model_dump()
    )
    request = json.dumps(client.requests[0]).casefold()
    assert "telemetry" not in request
    assert "ground_truth" not in request
    assert "scenario" not in request


def test_safe_provider_usage_metadata_is_carried_without_raw_payloads() -> None:
    client = MockGeminiClient([
        StructuredProviderResponse(
            payload=gemini_output(),
            usage=(("prompt_token_count", 11), ("total_token_count", 29)),
        )
    ])
    run = service(client).analyze(incident_brief())
    assert dict(run.provider_usage) == {
        "prompt_token_count": 11,
        "total_token_count": 29,
    }
    assert run.provider_latency_ms is not None and run.provider_latency_ms >= 0


def test_official_sdk_boundary_disables_hidden_retries_and_allowlists_usage() -> None:
    captured: dict[str, Any] = {}

    class FakeModels:
        def generate_content(self, **kwargs):
            captured["generate"] = kwargs
            return SimpleNamespace(
                text=json.dumps(gemini_output()),
                usage_metadata=SimpleNamespace(
                    prompt_token_count=7,
                    candidates_token_count=13,
                    total_token_count=20,
                    cached_content_token_count=None,
                    thoughts_token_count=None,
                    tool_use_prompt_token_count=None,
                    unsafe_field="must-not-cross",
                ),
            )

    class FakeClient:
        models = FakeModels()

        def close(self):
            captured["closed"] = True

    official = OfficialGoogleGenAIClient("not-a-real-key")

    def factory(**kwargs):
        captured["client"] = kwargs
        return FakeClient()

    official._client = factory
    result = official.generate_structured(
        model="gemini-test",
        incident_brief_json=incident_brief().model_dump_json(),
        response_schema=ReasoningOutput,
        timeout_seconds=1.0,
    )

    options = captured["client"]["http_options"]
    config = captured["generate"]["config"]
    assert options.timeout == 1000
    assert options.retry_options.attempts == 1
    assert config.response_schema is ReasoningOutput
    assert config.temperature == 0
    assert config.tools is None
    assert dict(result.usage) == {
        "prompt_token_count": 7,
        "candidates_token_count": 13,
        "total_token_count": 20,
    }
    assert captured["closed"] is True


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        ("not json", "invalid_output"),
        ({"schema_version": "reasoning-output-v2"}, "invalid_output"),
        (TimeoutError("slow"), "timeout"),
        (httpx.ReadTimeout("timed out"), "timeout"),
        (RuntimeError("429 quota exhausted"), "quota"),
        (RuntimeError("404 unsupported model"), "unsupported_model"),
    ],
)
def test_malformed_timeout_quota_and_unsupported_fall_back(response: object, reason: str) -> None:
    run = service(MockGeminiClient([response])).analyze(incident_brief())
    assert run.analysis.analysis_mode == "deterministic_fallback"
    assert run.analysis.provider == "deterministic"
    assert run.fallback_reason == reason
    assert run.provider_calls == 1


def test_unverifiable_provider_output_falls_back() -> None:
    raw = gemini_output()
    raw["claims"][0]["evidence_ids"] = ["invented"]  # type: ignore[index]
    run = service(MockGeminiClient([raw])).analyze(incident_brief())
    assert run.fallback_reason == "verification_failed"
    assert run.analysis.analysis_mode == "deterministic_fallback"


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("provider", "deterministic", "invalid_output"),
        ("analysis_mode", "deterministic", "invalid_output"),
        ("provider_model", "different-model", "verification_failed"),
    ],
)
def test_provider_cannot_spoof_integration_metadata(field: str, value: str, reason: str) -> None:
    raw = gemini_output()
    raw[field] = value
    run = service(MockGeminiClient([raw])).analyze(incident_brief())
    assert run.fallback_reason == reason
    assert run.analysis.analysis_mode == "deterministic_fallback"
    assert run.provider_calls == 1


def test_bounded_retry_then_success() -> None:
    client = MockGeminiClient([TimeoutError("slow"), gemini_output()])
    run = service(client, gemini_max_attempts=2).analyze(incident_brief())
    assert run.analysis.analysis_mode == "gemini_assisted"
    assert run.provider_calls == 2
    assert client.calls == 2


def test_verified_cache_avoids_a_second_provider_call() -> None:
    client = MockGeminiClient([gemini_output()])
    reasoning = service(client)
    first = reasoning.analyze(incident_brief())
    second = reasoning.analyze(incident_brief())
    assert first.cache_hit is False
    assert second.cache_hit is True
    assert second.provider_calls == 0
    assert client.calls == 1


def test_per_incident_call_limit_falls_back_without_unbounded_calls() -> None:
    first_bad = gemini_output()
    first_bad["leading_score"] = 0.80
    second_bad = gemini_output()
    second_bad["leading_score"] = 0.79
    client = MockGeminiClient([first_bad, second_bad])
    reasoning = service(client)
    first = reasoning.analyze(incident_brief())
    second = reasoning.analyze(incident_brief())
    assert first.fallback_reason == "verification_failed"
    assert second.fallback_reason == "call_limit"
    assert client.calls == 1


def test_enabled_mode_requires_injected_client() -> None:
    with pytest.raises(ValueError, match="injected adapter"):
        ReasoningService(ReasoningSettings(gemini_enabled=True))


def test_enabled_without_credentials_falls_back_locally_without_network() -> None:
    client = OfficialGoogleGenAIClient("")
    reasoning = ReasoningService(
        ReasoningSettings(gemini_enabled=True, gemini_max_attempts=2),
        gemini=GeminiAdapter(
            client=client,
            model="gemini-2.5-flash",
            timeout_seconds=1.0,
        ),
    )
    run = reasoning.analyze(incident_brief())
    assert run.analysis.analysis_mode == "deterministic_fallback"
    assert run.fallback_reason == "missing_credentials"
    assert run.provider_calls == 1


def test_provider_exception_taxonomy_is_narrow_and_safe() -> None:
    assert ProviderTimeout.reason_code == "timeout"
    assert ProviderQuotaExceeded.reason_code == "quota"
    assert ProviderUnsupportedModel.reason_code == "unsupported_model"
