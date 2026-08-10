"""Bounded optional-provider orchestration with deterministic fallback."""

from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from hashlib import sha256
from threading import Lock
from time import monotonic

from .deterministic import deterministic_reasoning
from .gemini import (
    GeminiAdapter,
    ProviderCredentialsUnavailable,
    ProviderFailure,
    ProviderInvalidResponse,
    ProviderQuotaExceeded,
    ProviderTimeout,
    ProviderUnsupportedModel,
)
from .models import IncidentBrief, ReasoningOutput, VerifiedAnalysis
from .renderer import render_verified_analysis
from .verifier import verify_reasoning_output


@dataclass(frozen=True, slots=True)
class ReasoningSettings:
    gemini_enabled: bool = False
    gemini_model: str = "gemini-2.5-flash"
    timeout_seconds: float = 8.0
    gemini_max_attempts: int = 2
    max_call_cycles_per_evidence: int = 1
    cache_entries: int = 128

    def __post_init__(self) -> None:
        if not self.gemini_model:
            raise ValueError("gemini_model is required")
        if not 0 < self.timeout_seconds <= 30:
            raise ValueError("timeout_seconds must be in (0,30]")
        if not 1 <= self.gemini_max_attempts <= 2:
            raise ValueError("gemini_max_attempts must be in [1,2]")
        if self.max_call_cycles_per_evidence != 1:
            raise ValueError("exactly one provider call-cycle per evidence hash is allowed")
        if not 1 <= self.cache_entries <= 1024:
            raise ValueError("cache_entries must be in [1,1024]")


@dataclass(frozen=True, slots=True)
class ReasoningRun:
    analysis: VerifiedAnalysis
    fallback_reason: str | None
    provider_calls: int
    cache_hit: bool
    provider_usage: tuple[tuple[str, int], ...] = ()
    provider_latency_ms: int | None = None


class VerifiedOutputCache:
    """Small in-memory cache containing verified structured output only."""

    def __init__(self, max_entries: int) -> None:
        self._max_entries = max_entries
        self._items: OrderedDict[str, ReasoningOutput] = OrderedDict()
        self._lock = Lock()

    def get(self, key: str) -> ReasoningOutput | None:
        with self._lock:
            value = self._items.get(key)
            if value is not None:
                self._items.move_to_end(key)
            return value

    def put(self, key: str, value: ReasoningOutput) -> None:
        with self._lock:
            self._items[key] = value
            self._items.move_to_end(key)
            while len(self._items) > self._max_entries:
                self._items.popitem(last=False)


@dataclass(slots=True)
class ReasoningService:
    settings: ReasoningSettings
    gemini: GeminiAdapter | None = None
    _cache: VerifiedOutputCache = field(init=False)
    _call_cycles: set[tuple[str, int, str]] = field(default_factory=set, init=False)
    _lock: Lock = field(default_factory=Lock, init=False)

    def __post_init__(self) -> None:
        self._cache = VerifiedOutputCache(self.settings.cache_entries)
        if self.settings.gemini_enabled and self.gemini is None:
            # Key/client construction belongs to the integration layer; this pure
            # service remains runnable without any SDK or credential.
            raise ValueError("enabled Gemini mode requires an injected adapter")

    def _cache_key(self, brief: IncidentBrief) -> str:
        material = (
            "reasoning-output-v2|incident-brief-v1|reasoning-brief-v1|"
            + self.settings.gemini_model
            + "|"
            + brief.model_dump_json()
        ).encode("utf-8")
        return sha256(material).hexdigest()

    def _take_call_cycle(self, brief: IncidentBrief, evidence_hash: str) -> bool:
        identity = (brief.incident_id, brief.incident_version, evidence_hash)
        with self._lock:
            if identity in self._call_cycles:
                return False
            self._call_cycles.add(identity)
            return True

    def _call_with_deadline(self, brief: IncidentBrief) -> ReasoningOutput:
        assert self.gemini is not None
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="yieldbridge-gemini")
        future = executor.submit(self.gemini.produce, brief)
        try:
            return future.result(timeout=self.settings.timeout_seconds)
        except FutureTimeout as exc:
            future.cancel()
            raise ProviderTimeout("Gemini exceeded the local deadline") from exc
        finally:
            # Do not turn an exceeded deadline into an unbounded wait.
            executor.shutdown(wait=False, cancel_futures=True)

    def _fallback(
        self,
        brief: IncidentBrief,
        reason: str,
        calls: int,
        *,
        usage: tuple[tuple[str, int], ...] = (),
        provider_latency_ms: int | None = None,
    ) -> ReasoningRun:
        output = deterministic_reasoning(brief, fallback=True)
        return ReasoningRun(
            analysis=render_verified_analysis(output, brief),
            fallback_reason=reason,
            provider_calls=calls,
            cache_hit=False,
            provider_usage=usage,
            provider_latency_ms=provider_latency_ms,
        )

    def analyze(self, brief: IncidentBrief) -> ReasoningRun:
        if not self.settings.gemini_enabled:
            output = deterministic_reasoning(brief)
            return ReasoningRun(
                analysis=render_verified_analysis(output, brief),
                fallback_reason=None,
                provider_calls=0,
                cache_hit=False,
            )

        key = self._cache_key(brief)
        cached = self._cache.get(key)
        if cached is not None:
            verification = verify_reasoning_output(cached, brief)
            if verification.status == "passed":
                return ReasoningRun(
                    analysis=render_verified_analysis(cached, brief),
                    fallback_reason=None,
                    provider_calls=0,
                    cache_hit=True,
                )

        if not self._take_call_cycle(brief, key):
            return self._fallback(brief, "call_limit", 0)

        calls = 0
        last_reason = "provider_unavailable"
        provider_started = monotonic()

        def elapsed_ms() -> int:
            return max(0, int((monotonic() - provider_started) * 1000))

        def usage() -> tuple[tuple[str, int], ...]:
            return tuple(getattr(self.gemini, "last_usage", ()))

        for attempt in range(self.settings.gemini_max_attempts):
            calls += 1
            try:
                output = self._call_with_deadline(brief)
            except ProviderQuotaExceeded:
                return self._fallback(
                    brief, "quota", calls, usage=usage(), provider_latency_ms=elapsed_ms()
                )
            except ProviderUnsupportedModel:
                return self._fallback(
                    brief, "unsupported_model", calls,
                    usage=usage(), provider_latency_ms=elapsed_ms(),
                )
            except ProviderCredentialsUnavailable:
                return self._fallback(
                    brief, "missing_credentials", calls,
                    usage=usage(), provider_latency_ms=elapsed_ms(),
                )
            except ProviderInvalidResponse:
                # Invalid structured output is not transient and must never be
                # amplified by another hosted request.
                return self._fallback(
                    brief, "invalid_output", calls,
                    usage=usage(), provider_latency_ms=elapsed_ms(),
                )
            except ProviderFailure as exc:
                last_reason = exc.reason_code
                if attempt + 1 < self.settings.gemini_max_attempts:
                    continue
                return self._fallback(
                    brief, last_reason, calls,
                    usage=usage(), provider_latency_ms=elapsed_ms(),
                )

            if (
                output.provider != "gemini"
                or output.analysis_mode != "gemini_assisted"
                or output.provider_model != self.settings.gemini_model
            ):
                return self._fallback(
                    brief, "verification_failed", calls,
                    usage=usage(), provider_latency_ms=elapsed_ms(),
                )
            verification = verify_reasoning_output(output, brief)
            if verification.status == "passed" and verification.output is not None:
                self._cache.put(key, verification.output)
                return ReasoningRun(
                    analysis=render_verified_analysis(verification.output, brief),
                    fallback_reason=None,
                    provider_calls=calls,
                    cache_hit=False,
                    provider_usage=usage(),
                    provider_latency_ms=elapsed_ms(),
                )
            # Evidence or contract violations are deterministic for this
            # attempt and fall back immediately instead of retrying a model.
            return self._fallback(
                brief, "verification_failed", calls,
                usage=usage(), provider_latency_ms=elapsed_ms(),
            )
        return self._fallback(
            brief, last_reason, calls, usage=usage(), provider_latency_ms=elapsed_ms()
        )
