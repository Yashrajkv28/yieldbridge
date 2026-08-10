from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime
import json
import re
from types import SimpleNamespace

import pytest

from yieldbridge_api.reasoning.gemini import ProviderFailure
from yieldbridge_api.reasoning.service import ReasoningService, ReasoningSettings
from yieldbridge_api.reasoning_runtime import (
    IncidentVersionConflictError,
    canonical_brief_sha256,
    enqueue_analysis_job,
    load_cached_analysis,
    load_incident_brief,
    process_analysis_job,
    recover_interrupted_reasoning_jobs,
)


NOW = datetime(2026, 8, 6, tzinfo=UTC)


class _Result:
    def __init__(self, *, first=None, rows=(), rowcount=0):
        self._first = first
        self._rows = list(rows)
        self.rowcount = rowcount

    def first(self):
        return self._first

    def all(self):
        return self._rows


def _row(**values):
    return SimpleNamespace(**values)


class _MemoryConnection:
    def __init__(self, engine: "_MemoryEngine") -> None:
        self.engine = engine

    def execute(self, statement, params=None):
        sql = str(statement)
        values = dict(params or {})
        self.engine.calls.append((self.engine.current_transaction, sql, values))
        state = self.engine
        if "reasoning:incident-version */" in sql:
            if state.incident_version is None:
                return _Result(first=None)
            return _Result(first=_row(id=state.incident_id, version=state.incident_version))
        if "reasoning:public-candidates */" in sql:
            return _Result(rows=state.candidates)
        if "reasoning:public-evidence */" in sql:
            return _Result(rows=state.evidence)
        if "reasoning:cached-analysis */" in sql:
            cached = state.cached_analysis
            if cached is not None and cached.evidence_set_hash != values["evidence_set_hash"]:
                cached = None
            return _Result(first=cached)
        if "reasoning:existing-job */" in sql:
            for job_id, request in state.requests.items():
                if (
                    request.incident_id == values["incident_id"]
                    and request.requested_incident_version == values["incident_version"]
                    and request.evidence_set_hash == values["evidence_set_hash"]
                ):
                    return _Result(first=_row(
                        id=job_id,
                        status=state.jobs[job_id],
                        outbound_call_cycles=request.outbound_call_cycles,
                    ))
            return _Result(first=None)
        if "reasoning:insert-job */" in sql:
            state.jobs[values["id"]] = "queued"
            return _Result()
        if "reasoning:insert-job-request */" in sql:
            state.requests[values["job_id"]] = _row(
                incident_id=values["incident_id"],
                requested_incident_version=values["incident_version"],
                evidence_set_hash=values["evidence_set_hash"],
                outbound_call_cycles=0,
            )
            return _Result()
        if "reasoning:claim-job */" in sql:
            candidates = [
                key
                for key, status in state.jobs.items()
                if status == "queued" and ("job_id" not in values or key == values["job_id"])
            ]
            if not candidates:
                return _Result(first=None)
            job_id = sorted(candidates)[0]
            request = state.requests[job_id]
            return _Result(first=_row(
                id=job_id,
                incident_id=request.incident_id,
                requested_incident_version=request.requested_incident_version,
                evidence_set_hash=request.evidence_set_hash,
                outbound_call_cycles=request.outbound_call_cycles,
            ))
        if "reasoning:mark-running */" in sql:
            state.jobs[values["job_id"]] = "running"
            return _Result()
        if "reasoning:reserve-provider-cycle */" in sql:
            request = state.requests[values["job_id"]]
            if request.outbound_call_cycles < 1:
                request.outbound_call_cycles += 1
            return _Result()
        if "reasoning:mark-failed */" in sql:
            state.jobs[values["job_id"]] = "failed"
            return _Result()
        if "reasoning:insert-attempt */" in sql or "reasoning:insert-provider-attempt */" in sql:
            record = dict(values)
            if "reasoning:insert-provider-attempt */" in sql:
                record["provider"] = "gemini"
                record["analysis_mode"] = "gemini_assisted"
            state.attempts.append(record)
            return _Result()
        if "reasoning:insert-verification */" in sql:
            state.verifications.append(values)
            return _Result()
        if "reasoning:insert-analysis */" in sql:
            state.analysis_inserts.append(values)
            state.cached_analysis = _row(
                id=values["id"],
                incident_id=values["incident_id"],
                incident_version=values["incident_version"],
                evidence_set_hash=values["evidence_set_hash"],
                analysis_mode=values["analysis_mode"],
                provider=values["provider"],
                provider_model=values["provider_model"],
                leading_hypothesis=values["leading_hypothesis"],
                leading_score=values["leading_score"],
                confidence_label=values["confidence_label"],
                claims_json=values["claims"],
                alternatives_json=values["alternatives"],
                recommended_actions_json=values["actions"],
                limitation_codes=values["limitations"],
                verification_status="passed",
                verifier_version="reasoning-verifier-v1",
                rendered_json=values["rendered"],
                created_at=values["created_at"],
            )
            return _Result()
        if "reasoning:insert-recommendation */" in sql:
            state.recommendations.append(values)
            return _Result()
        if "reasoning:set-current-analysis */" in sql:
            if state.incident_version == values["incident_version"]:
                state.latest_analysis_id = values["analysis_id"]
            return _Result()
        if "reasoning:complete-job */" in sql:
            state.jobs[values["job_id"]] = values["status"]
            state.job_results[values["job_id"]] = values["analysis_id"]
            return _Result()
        if "reasoning:recover-interrupted */" in sql:
            recovered = 0
            for job_id, status in tuple(state.jobs.items()):
                if status == "running":
                    state.jobs[job_id] = "queued"
                    recovered += 1
            return _Result(rowcount=recovered)
        raise AssertionError(f"unexpected SQL: {sql}")


class _MemoryEngine:
    def __init__(self) -> None:
        self.incident_id = "inc_public_1"
        self.incident_version: int | None = 1
        self.candidates = [
            _row(
                hypothesis="PKG_ALIGNMENT_DRIFT",
                score=0.8,
                score_version="candidate-score-v1",
                confidence_label="strongly_supported",
                temporal_precedence=0.9,
                affected_population_match=0.7,
                statistical_association=0.8,
                fault_signature_match=0.75,
                data_quality_score=0.95,
                evidence_ids=["ev_public_1"],
            )
        ]
        self.evidence = [
            _row(
                id="ev_public_1",
                evidence_version=1,
                evidence_type="temporal",
                metric_key="alignment.precedes_failure",
                value_json=0.9,
                unit="ratio",
                sample_size=30,
                method_version="candidate-evidence-v1",
            )
        ]
        self.cached_analysis = None
        self.jobs: dict[str, str] = {}
        self.requests: dict[str, SimpleNamespace] = {}
        self.attempts: list[dict[str, object]] = []
        self.verifications: list[dict[str, object]] = []
        self.analysis_inserts: list[dict[str, object]] = []
        self.recommendations: list[dict[str, object]] = []
        self.job_results: dict[str, str] = {}
        self.latest_analysis_id: str | None = None
        self.calls: list[tuple[int | None, str, dict[str, object]]] = []
        self.current_transaction: int | None = None
        self._transaction_counter = 0
        self.connection_value = _MemoryConnection(self)

    @contextmanager
    def connect(self):
        previous = self.current_transaction
        self.current_transaction = None
        try:
            yield self.connection_value
        finally:
            self.current_transaction = previous

    @contextmanager
    def begin(self):
        previous = self.current_transaction
        self._transaction_counter += 1
        self.current_transaction = self._transaction_counter
        try:
            yield self.connection_value
        finally:
            self.current_transaction = previous


class _AlwaysUnavailable:
    def __init__(self) -> None:
        self.calls = 0

    def produce(self, brief):
        self.calls += 1
        raise ProviderFailure("unavailable")


def _deterministic_service() -> ReasoningService:
    return ReasoningService(ReasoningSettings(gemini_enabled=False))


def test_brief_loader_is_closed_to_current_public_aggregate_rows() -> None:
    engine = _MemoryEngine()
    brief = load_incident_brief(engine, engine.incident_id, expected_version=1)  # type: ignore[arg-type]

    assert brief.incident_version == 1
    assert brief.candidates[0].evidence_ids == ("ev_public_1",)
    assert brief.evidence[0].value_path == "/value"
    assert brief.limitation_codes == ("SIMULATED_ONLY",)
    assert re.fullmatch(r"[0-9a-f]{64}", canonical_brief_sha256(brief))
    sql = "\n".join(call[1].lower() for call in engine.calls)
    assert "candidate_scores" in sql and "analytical_evidence" in sql
    assert not any(
        forbidden in sql
        for forbidden in ("accepted_events", "analytical_evidence_sources", "private.", "ground_truth")
    )


def test_expected_version_and_job_enqueue_are_fail_closed_and_idempotent() -> None:
    engine = _MemoryEngine()
    with pytest.raises(IncidentVersionConflictError) as captured:
        load_incident_brief(engine, engine.incident_id, expected_version=2)  # type: ignore[arg-type]
    assert (captured.value.expected, captured.value.actual) == (2, 1)

    first = enqueue_analysis_job(
        engine, incident_id=engine.incident_id, expected_version=1,
        requester_user_id="local-engineer",
    )  # type: ignore[arg-type]
    second = enqueue_analysis_job(
        engine, incident_id=engine.incident_id, expected_version=1,
        requester_user_id="local-engineer",
    )  # type: ignore[arg-type]
    assert first.job_id == second.job_id
    assert first.evidence_set_hash == second.evidence_set_hash
    assert re.fullmatch(r"job_[0-9a-f]{32}", first.job_id or "")
    assert len(engine.jobs) == 1


def test_deterministic_job_persists_and_promotes_one_atomic_verified_analysis() -> None:
    engine = _MemoryEngine()
    queued = enqueue_analysis_job(
        engine, incident_id=engine.incident_id, expected_version=1,
        requester_user_id="local-engineer",
    )  # type: ignore[arg-type]
    result = process_analysis_job(
        engine, _deterministic_service(), queued.job_id or ""
    )  # type: ignore[arg-type]

    assert result is not None and result.status == "succeeded"
    assert result.analysis is not None
    assert result.analysis.analysis_mode == "deterministic"
    assert re.fullmatch(r"ana_[0-9a-f]{32}", result.analysis.analysis_id)
    assert re.fullmatch(r"att_[0-9a-f]{32}", str(engine.attempts[0]["id"]))
    assert re.fullmatch(r"ver_[0-9a-f]{32}", str(engine.verifications[0]["id"]))
    assert re.fullmatch(r"rec_[0-9a-f]{32}", str(engine.recommendations[0]["id"]))
    assert engine.jobs[queued.job_id or ""] == "succeeded"
    assert engine.latest_analysis_id == result.analysis.analysis_id
    assert engine.recommendations[0]["hypothesis"] == "PKG_ALIGNMENT_DRIFT"
    assert engine.attempts[0]["evidence_set_hash"] == queued.evidence_set_hash

    persisted_markers = {
        "reasoning:insert-attempt */",
        "reasoning:insert-verification */",
        "reasoning:insert-analysis */",
        "reasoning:insert-recommendation */",
        "reasoning:set-current-analysis */",
        "reasoning:complete-job */",
    }
    transaction_ids = {
        transaction
        for transaction, sql, _ in engine.calls
        if any(marker in sql for marker in persisted_markers)
    }
    assert len(transaction_ids) == 1


def test_persisted_verified_analysis_is_a_durable_cache_hit() -> None:
    engine = _MemoryEngine()
    queued = enqueue_analysis_job(
        engine, incident_id=engine.incident_id, expected_version=1,
        requester_user_id="local-engineer",
    )  # type: ignore[arg-type]
    processed = process_analysis_job(
        engine, _deterministic_service(), queued.job_id or ""
    )  # type: ignore[arg-type]
    assert processed is not None and processed.analysis is not None

    cached = load_cached_analysis(engine, engine.incident_id)  # type: ignore[arg-type]
    assert cached == processed.analysis
    again = enqueue_analysis_job(
        engine, incident_id=engine.incident_id, expected_version=1,
        requester_user_id="another-engineer",
    )  # type: ignore[arg-type]
    assert again.cache_hit is True
    assert again.analysis == cached
    assert again.job_id is None
    assert len(engine.jobs) == 1


def test_absent_current_evidence_means_no_cached_analysis_not_a_read_failure() -> None:
    engine = _MemoryEngine()
    engine.candidates = []
    engine.evidence = []

    assert load_cached_analysis(engine, engine.incident_id) is None  # type: ignore[arg-type]


def test_durable_cache_is_scoped_to_the_canonical_evidence_hash() -> None:
    engine = _MemoryEngine()
    first = enqueue_analysis_job(
        engine, incident_id=engine.incident_id, expected_version=1,
        requester_user_id="local-engineer",
    )  # type: ignore[arg-type]
    processed = process_analysis_job(
        engine, _deterministic_service(), first.job_id or ""
    )  # type: ignore[arg-type]
    assert processed is not None and processed.analysis is not None

    engine.evidence[0].value_json = 0.55
    second = enqueue_analysis_job(
        engine, incident_id=engine.incident_id, expected_version=1,
        requester_user_id="local-engineer",
    )  # type: ignore[arg-type]
    assert second.cache_hit is False
    assert second.evidence_set_hash != first.evidence_set_hash
    assert second.job_id is not None and second.job_id != first.job_id


def test_changed_version_or_evidence_cannot_become_current() -> None:
    for mutation, expected_reason in (
        ("version", "incident_version_changed"),
        ("evidence", "evidence_set_changed"),
    ):
        engine = _MemoryEngine()
        queued = enqueue_analysis_job(
            engine, incident_id=engine.incident_id, expected_version=1,
            requester_user_id="local-engineer",
        )  # type: ignore[arg-type]
        if mutation == "version":
            engine.incident_version = 2
        else:
            engine.evidence[0].value_json = 0.5
        result = process_analysis_job(
            engine, _deterministic_service(), queued.job_id or ""
        )  # type: ignore[arg-type]
        assert result is not None and result.status == "failed"
        assert result.failure_reason == expected_reason
        assert engine.latest_analysis_id is None
        assert engine.analysis_inserts == []


def test_evidence_growth_during_reasoning_cannot_be_promoted() -> None:
    engine = _MemoryEngine()

    class MutatingService:
        settings = ReasoningSettings(gemini_enabled=False)

        def analyze(self, brief):
            run = _deterministic_service().analyze(brief)
            engine.evidence[0].value_json = 0.42
            return run

    queued = enqueue_analysis_job(
        engine, incident_id=engine.incident_id, expected_version=1,
        requester_user_id="local-engineer",
    )  # type: ignore[arg-type]
    result = process_analysis_job(
        engine, MutatingService(), queued.job_id or ""  # type: ignore[arg-type]
    )  # type: ignore[arg-type]
    assert result is not None and result.status == "failed"
    assert result.failure_reason == "evidence_set_changed"
    assert engine.latest_analysis_id is None
    assert engine.analysis_inserts == []


def test_enabled_provider_failure_is_persisted_as_deterministic_fallback() -> None:
    engine = _MemoryEngine()
    adapter = _AlwaysUnavailable()
    service = ReasoningService(
        ReasoningSettings(gemini_enabled=True, gemini_max_attempts=2),
        gemini=adapter,  # type: ignore[arg-type]
    )
    queued = enqueue_analysis_job(
        engine, incident_id=engine.incident_id, expected_version=1,
        requester_user_id="local-engineer",
    )  # type: ignore[arg-type]
    result = process_analysis_job(engine, service, queued.job_id or "")  # type: ignore[arg-type]

    assert result is not None and result.status == "fallback_succeeded"
    assert result.analysis is not None
    assert result.analysis.analysis_mode == "deterministic_fallback"
    assert result.analysis.provider == "deterministic"
    assert adapter.calls == 2
    assert engine.requests[queued.job_id or ""].outbound_call_cycles == 1
    assert len(engine.attempts) == 2
    assert engine.attempts[0]["provider"] == "gemini"
    assert engine.attempts[0]["outbound_attempt_count"] == 2
    assert engine.attempts[0]["fallback_reason"] == "provider_unavailable"
    assert int(engine.attempts[0]["provider_latency_ms"]) >= 0
    assert json.loads(str(engine.attempts[0]["token_usage"])) == {}
    assert engine.attempts[1]["provider"] == "deterministic"
    assert engine.attempts[1]["outbound_attempt_count"] == 0
    assert json.loads(str(engine.analysis_inserts[0]["limitations"])) == ["SIMULATED_ONLY"]


def test_interrupted_job_is_requeued_without_resetting_provider_reservation() -> None:
    engine = _MemoryEngine()
    queued = enqueue_analysis_job(
        engine, incident_id=engine.incident_id, expected_version=1,
        requester_user_id="local-engineer",
    )  # type: ignore[arg-type]
    engine.jobs[queued.job_id or ""] = "running"
    engine.requests[queued.job_id or ""].outbound_call_cycles = 1

    assert recover_interrupted_reasoning_jobs(engine) == 1  # type: ignore[arg-type]
    assert engine.jobs[queued.job_id or ""] == "queued"
    assert engine.requests[queued.job_id or ""].outbound_call_cycles == 1
