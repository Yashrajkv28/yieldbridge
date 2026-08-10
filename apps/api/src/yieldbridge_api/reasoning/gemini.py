"""Narrow optional Gemini client boundary.

There are deliberately no database, web, tool, code-execution, or equipment
interfaces here. The only provider input is a validated aggregate IncidentBrief.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Any, Protocol

from .models import IncidentBrief, ReasoningOutput
from .verifier import parse_reasoning_output


class ProviderFailure(RuntimeError):
    reason_code = "provider_unavailable"


class ProviderTimeout(ProviderFailure):
    reason_code = "timeout"


class ProviderQuotaExceeded(ProviderFailure):
    reason_code = "quota"


class ProviderUnsupportedModel(ProviderFailure):
    reason_code = "unsupported_model"


class ProviderInvalidResponse(ProviderFailure):
    reason_code = "invalid_output"


class ProviderCredentialsUnavailable(ProviderFailure):
    reason_code = "missing_credentials"


@dataclass(frozen=True, slots=True)
class StructuredProviderResponse:
    payload: str | dict[str, Any]
    usage: tuple[tuple[str, int], ...] = ()


class StructuredGeminiClient(Protocol):
    def generate_structured(
        self,
        *,
        model: str,
        incident_brief_json: str,
        response_schema: type[ReasoningOutput],
        timeout_seconds: float,
    ) -> str | dict[str, Any] | StructuredProviderResponse: ...


@dataclass(slots=True)
class OfficialGoogleGenAIClient:
    """Official ``google-genai`` SDK, imported only when explicitly enabled."""

    api_key: str
    _client: Any = None

    def __post_init__(self) -> None:
        if not self.api_key:
            # Enabled-but-unprovisioned mode must remain locally runnable; the
            # call boundary reports a safe provider failure and deterministic
            # reasoning takes over.
            return
        try:
            from google import genai  # type: ignore[import-not-found]
        except ImportError as exc:
            raise ProviderFailure("google-genai is not installed") from exc
        # Keep the SDK import behind the enabled adapter boundary. A client with
        # the exact per-call transport deadline is constructed in ``generate``.
        self._client = genai.Client

    def generate_structured(
        self,
        *,
        model: str,
        incident_brief_json: str,
        response_schema: type[ReasoningOutput],
        timeout_seconds: float,
    ) -> StructuredProviderResponse:
        if self._client is None:
            raise ProviderCredentialsUnavailable("Gemini credentials are unavailable")
        # No tools are configured. The provider sees one aggregate JSON object
        # and must return schema-constrained JSON without prose.
        from google.genai import types  # type: ignore[import-not-found]

        config = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=response_schema,
            temperature=0,
            candidate_count=1,
            max_output_tokens=4096,
            system_instruction=(
                "Return only the requested structured incident-analysis JSON. "
                "Use only the supplied candidate and evidence identifiers and values. "
                "Do not calculate KPIs, claim confirmation, or propose equipment commands."
            ),
        )
        client = self._client(
            api_key=self.api_key,
            http_options=types.HttpOptions(
                timeout=int(timeout_seconds * 1000),
                # The orchestration layer owns the exact two-total-attempt
                # ceiling, so the SDK transport must not add hidden retries.
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        try:
            response = client.models.generate_content(
                model=model,
                contents=incident_brief_json,
                config=config,
            )
        finally:
            close = getattr(client, "close", None)
            if callable(close):
                close()
        if not getattr(response, "text", None):
            raise ProviderInvalidResponse("Gemini returned no structured text")
        usage: list[tuple[str, int]] = []
        metadata = getattr(response, "usage_metadata", None)
        for field_name in (
            "prompt_token_count",
            "candidates_token_count",
            "total_token_count",
            "cached_content_token_count",
            "thoughts_token_count",
            "tool_use_prompt_token_count",
        ):
            value = getattr(metadata, field_name, None) if metadata is not None else None
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                usage.append((field_name, value))
        return StructuredProviderResponse(payload=str(response.text), usage=tuple(usage))


@dataclass(slots=True)
class GeminiAdapter:
    client: StructuredGeminiClient
    model: str
    timeout_seconds: float
    last_usage: tuple[tuple[str, int], ...] = field(default=(), init=False)

    def produce(self, brief: IncidentBrief) -> ReasoningOutput:
        if not self.model or self.timeout_seconds <= 0:
            raise ValueError("valid Gemini model and timeout are required")
        self.last_usage = ()
        try:
            raw_response = self.client.generate_structured(
                model=self.model,
                incident_brief_json=brief.model_dump_json(),
                response_schema=ReasoningOutput,
                timeout_seconds=self.timeout_seconds,
            )
        except ProviderFailure:
            raise
        except TimeoutError as exc:
            raise ProviderTimeout("Gemini timed out") from exc
        except Exception as exc:
            # Provider-specific exception objects never cross the adapter.
            message = type(exc).__name__.casefold() + " " + str(exc).casefold()
            if "timeout" in message or "timed out" in message:
                raise ProviderTimeout("Gemini timed out") from exc
            if "quota" in message or "resourceexhausted" in message or "429" in message:
                raise ProviderQuotaExceeded("Gemini quota unavailable") from exc
            if "unsupported" in message or "notfound" in message or "404" in message:
                raise ProviderUnsupportedModel("Gemini model unsupported") from exc
            raise ProviderFailure("Gemini unavailable") from exc
        if isinstance(raw_response, StructuredProviderResponse):
            raw = raw_response.payload
            self.last_usage = raw_response.usage
        else:
            raw = raw_response
            self.last_usage = ()
        try:
            if isinstance(raw, dict):
                raw = json.dumps(raw, ensure_ascii=True)
            return parse_reasoning_output(raw)
        except Exception as exc:
            raise ProviderInvalidResponse("Gemini returned invalid structured output") from exc
