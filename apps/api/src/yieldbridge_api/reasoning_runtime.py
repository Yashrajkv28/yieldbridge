"""Durable public-data integration for the optional Stage 4 reasoning core.

The runtime deliberately builds the provider brief from only the current
incident's public ``candidate_scores`` and ``analytical_evidence`` rows.  It
does not join any event, simulator-private, or source-provenance table.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
import json
from time import monotonic
from typing import Any
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from yieldbridge_api.analytics.models import EvidenceType, Hypothesis
from yieldbridge_api.reasoning.deterministic import deterministic_reasoning
from yieldbridge_api.reasoning.models import (
    CandidateBrief,
    CandidateComponentsBrief,
    EvidenceBrief,
    IncidentBrief,
    VerifiedAnalysis,
)
from yieldbridge_api.reasoning.renderer import render_verified_analysis
from yieldbridge_api.reasoning.service import ReasoningRun, ReasoningService


PROMPT_TEMPLATE_VERSION = "reasoning-brief-v1"


class IncidentNotFoundError(LookupError):
    """The requested public incident does not exist."""


class IncidentVersionConflictError(RuntimeError):
    """The caller or worker targeted an incident version that is no longer current."""

    def __init__(self, incident_id: str, expected: int, actual: int) -> None:
        super().__init__(
            f"incident {incident_id} expected version {expected}, current version is {actual}"
        )
        self.incident_id = incident_id
        self.expected = expected
        self.actual = actual


class IncidentEvidenceUnavailableError(RuntimeError):
    """The current incident has no complete validated candidate/evidence set."""


@dataclass(frozen=True, slots=True)
class AnalysisEnqueueResult:
    incident_id: str
    incident_version: int
    evidence_set_hash: str
    job_id: str | None
    job_status: str | None
    analysis: VerifiedAnalysis | None
    call_limit_reached: bool = False

    @property
    def cache_hit(self) -> bool:
        return self.analysis is not None


@dataclass(frozen=True, slots=True)
class AnalysisProcessResult:
    job_id: str
    status: str
    analysis: VerifiedAnalysis | None
    failure_reason: str | None = None


def _id(prefix: str) -> str:
    """Return an identifier accepted by the Stage 4 database checks."""

    return prefix + uuid4().hex


def _json_value(value: object) -> object:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _json_array(value: object) -> tuple[object, ...]:
    parsed = _json_value(value)
    if parsed is None:
        return ()
    if not isinstance(parsed, (list, tuple)):
        raise IncidentEvidenceUnavailableError("expected a stored JSON array")
    return tuple(parsed)


def _canonical_json(value: object) -> str:
    return json.dumps(
        value,
        allow_nan=False,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
        default=lambda item: item.isoformat() if isinstance(item, datetime) else str(item),
    )


def canonical_brief_sha256(brief: IncidentBrief) -> str:
    """Hash the closed aggregate wire value using canonical JSON."""

    payload = brief.model_dump(mode="json")
    return sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _incident_version(connection: Connection, incident_id: str, *, lock: bool) -> int:
    suffix = " FOR UPDATE" if lock else ""
    row = connection.execute(
        text(
            """/* reasoning:incident-version */
            SELECT id,version FROM incidents WHERE id=:incident_id""" + suffix
        ),
        {"incident_id": incident_id},
    ).first()
    if row is None:
        raise IncidentNotFoundError(incident_id)
    return int(row.version)


def _load_incident_brief(
    connection: Connection,
    incident_id: str,
    *,
    expected_version: int | None = None,
    lock_incident: bool = False,
) -> IncidentBrief:
    version = _incident_version(connection, incident_id, lock=lock_incident)
    if expected_version is not None and version != expected_version:
        raise IncidentVersionConflictError(incident_id, expected_version, version)

    candidate_rows = connection.execute(
        text("""/* reasoning:public-candidates */
            SELECT hypothesis,score,score_version,confidence_label,
                   temporal_precedence,affected_population_match,
                   statistical_association,fault_signature_match,
                   data_quality_score,evidence_ids
            FROM candidate_scores
            WHERE incident_id=:incident_id AND incident_version=:incident_version
            ORDER BY score DESC,hypothesis ASC
        """),
        {"incident_id": incident_id, "incident_version": version},
    ).all()
    evidence_rows = connection.execute(
        text("""/* reasoning:public-evidence */
            SELECT id,evidence_version,evidence_type,metric_key,value_json,unit,
                   sample_size,method_version
            FROM analytical_evidence
            WHERE owner_type='incident' AND incident_id=:incident_id
              AND incident_version=:incident_version
            ORDER BY id ASC,evidence_version ASC
        """),
        {"incident_id": incident_id, "incident_version": version},
    ).all()
    if not candidate_rows or not evidence_rows:
        raise IncidentEvidenceUnavailableError(
            "incident reasoning requires current candidate scores and analytical evidence"
        )

    evidence: list[EvidenceBrief] = []
    for row in evidence_rows:
        value = _json_value(row.value_json)
        if isinstance(value, int) and not isinstance(value, bool):
            value = float(value)
        evidence.append(
            EvidenceBrief(
                evidence_id=str(row.id),
                evidence_version=int(row.evidence_version),
                incident_id=incident_id,
                incident_version=version,
                evidence_type=EvidenceType(str(row.evidence_type)),
                metric_key=str(row.metric_key),
                value_path="/value",
                value=value,  # type: ignore[arg-type]
                unit=None if row.unit is None else str(row.unit),
                sample_size=int(row.sample_size),
                method_version=str(row.method_version),
            )
        )

    candidates = tuple(
        CandidateBrief(
            hypothesis=Hypothesis(str(row.hypothesis)),
            score=float(row.score),
            confidence_label=str(row.confidence_label),  # type: ignore[arg-type]
            score_version=str(row.score_version),  # type: ignore[arg-type]
            components=CandidateComponentsBrief(
                temporal_precedence=float(row.temporal_precedence),
                affected_population_match=float(row.affected_population_match),
                statistical_association=float(row.statistical_association),
                fault_signature_match=float(row.fault_signature_match),
                data_quality_score=float(row.data_quality_score),
            ),
            evidence_ids=tuple(str(item) for item in _json_array(row.evidence_ids)),
        )
        for row in candidate_rows
    )
    return IncidentBrief(
        incident_id=incident_id,
        incident_version=version,
        candidates=candidates,
        evidence=tuple(evidence),
        limitation_codes=("SIMULATED_ONLY",),
    )


def load_incident_brief(
    engine: Engine,
    incident_id: str,
    *,
    expected_version: int | None = None,
) -> IncidentBrief:
    """Load the closed current-version provider brief through the public engine."""

    with engine.connect() as connection:
        return _load_incident_brief(
            connection, incident_id, expected_version=expected_version
        )


def _load_cached_analysis(
    connection: Connection,
    incident_id: str,
    incident_version: int,
    evidence_set_hash: str,
) -> VerifiedAnalysis | None:
    row = connection.execute(
        text("""/* reasoning:cached-analysis */
            SELECT id,incident_id,incident_version,analysis_mode,provider,provider_model,
                   leading_hypothesis,leading_score,confidence_label,claims_json,
                   alternatives_json,recommended_actions_json,limitation_codes,
                   verification_status,verifier_version,rendered_json,created_at
            FROM incident_analyses
            WHERE incident_id=:incident_id AND incident_version=:incident_version
              AND evidence_set_hash=:evidence_set_hash
              AND verification_status='passed'
            LIMIT 1
        """),
        {
            "incident_id": incident_id,
            "incident_version": incident_version,
            "evidence_set_hash": evidence_set_hash,
        },
    ).first()
    if row is None:
        return None
    created_at = row.created_at
    if isinstance(created_at, datetime):
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)
        else:
            created_at = created_at.astimezone(UTC)
        created_value: object = created_at.isoformat()
    else:
        created_value = created_at
    payload = {
        "analysis_id": row.id,
        "incident_id": row.incident_id,
        "incident_version": row.incident_version,
        "analysis_mode": row.analysis_mode,
        "provider": row.provider,
        "provider_model": row.provider_model,
        "leading_hypothesis": row.leading_hypothesis,
        "leading_score": row.leading_score,
        "confidence_label": row.confidence_label,
        "claims": _json_value(row.claims_json),
        "alternatives": _json_value(row.alternatives_json),
        "recommended_actions": _json_value(row.recommended_actions_json),
        "limitation_codes": _json_value(row.limitation_codes),
        "verification_status": row.verification_status,
        "verifier_version": row.verifier_version,
        "render": _json_value(row.rendered_json),
        "created_at": created_value,
        "simulated": True,
    }
    return VerifiedAnalysis.model_validate_json(_canonical_json(payload))


def load_cached_analysis(
    engine: Engine, incident_id: str, *, incident_version: int | None = None
) -> VerifiedAnalysis | None:
    with engine.connect() as connection:
        try:
            brief = _load_incident_brief(
                connection,
                incident_id,
                expected_version=incident_version,
                lock_incident=False,
            )
        except IncidentEvidenceUnavailableError:
            # Incident detail is valid before aggregate evidence is ready and
            # immediately after any safely rolled-forward workflow snapshot.
            # Analysis creation remains fail-closed through load_incident_brief.
            return None
        return _load_cached_analysis(
            connection,
            incident_id,
            brief.incident_version,
            canonical_brief_sha256(brief),
        )


def enqueue_analysis_job(
    engine: Engine,
    *,
    incident_id: str,
    expected_version: int,
    requester_user_id: str,
) -> AnalysisEnqueueResult:
    """Return a verified cache hit or idempotently queue one durable job."""

    with engine.begin() as connection:
        brief = _load_incident_brief(
            connection,
            incident_id,
            expected_version=expected_version,
            lock_incident=True,
        )
        evidence_hash = canonical_brief_sha256(brief)
        cached = _load_cached_analysis(
            connection, incident_id, expected_version, evidence_hash
        )
        if cached is not None:
            return AnalysisEnqueueResult(
                incident_id,
                expected_version,
                evidence_hash,
                None,
                None,
                cached,
            )

        existing = connection.execute(
            text("""/* reasoning:existing-job */
                SELECT j.id,j.status,r.outbound_call_cycles
                FROM analysis_job_requests r JOIN jobs j ON j.id=r.job_id
                WHERE r.incident_id=:incident_id
                  AND r.requested_incident_version=:incident_version
                  AND r.evidence_set_hash=:evidence_set_hash
                LIMIT 1
            """),
            {
                "incident_id": incident_id,
                "incident_version": expected_version,
                "evidence_set_hash": evidence_hash,
            },
        ).first()
        if existing is not None:
            return AnalysisEnqueueResult(
                incident_id,
                expected_version,
                evidence_hash,
                str(existing.id),
                str(existing.status),
                None,
                bool(
                    str(existing.status) == "failed"
                    and int(existing.outbound_call_cycles) >= 1
                ),
            )

        job_id = _id("job_")
        connection.execute(
            text("""/* reasoning:insert-job */
                INSERT INTO jobs(
                  id,job_type,resource_id,requester_user_id,status,created_at)
                VALUES(:id,'incident_analysis',:incident_id,:requester_user_id,'queued',now())
            """),
            {
                "id": job_id,
                "incident_id": incident_id,
                "requester_user_id": requester_user_id,
            },
        )
        connection.execute(
            text("""/* reasoning:insert-job-request */
                INSERT INTO analysis_job_requests(
                  job_id,incident_id,requested_incident_version,evidence_set_hash,
                  outbound_call_cycles,created_at)
                VALUES(:job_id,:incident_id,:incident_version,:evidence_set_hash,0,now())
            """),
            {
                "job_id": job_id,
                "incident_id": incident_id,
                "incident_version": expected_version,
                "evidence_set_hash": evidence_hash,
            },
        )
        return AnalysisEnqueueResult(
            incident_id,
            expected_version,
            evidence_hash,
            job_id,
            "queued",
            None,
        )


def _claim_job(
    engine: Engine, service: ReasoningService, job_id: str | None
) -> object | None:
    with engine.begin() as connection:
        identity_filter = " AND j.id=:job_id" if job_id is not None else ""
        params = {} if job_id is None else {"job_id": job_id}
        row = connection.execute(
            text("""/* reasoning:claim-job */
                SELECT j.id,r.incident_id,r.requested_incident_version,
                       r.evidence_set_hash,r.outbound_call_cycles
                FROM jobs j JOIN analysis_job_requests r ON r.job_id=j.id
                WHERE j.job_type='incident_analysis' AND j.status='queued'
            """ + identity_filter + " ORDER BY j.created_at,j.id FOR UPDATE OF j SKIP LOCKED LIMIT 1"),
            params,
        ).first()
        if row is None:
            return None
        connection.execute(
            text("""/* reasoning:mark-running */
                UPDATE jobs SET status='running' WHERE id=:job_id AND status='queued'
            """),
            {"job_id": row.id},
        )
        if service.settings.gemini_enabled:
            connection.execute(
                text("""/* reasoning:reserve-provider-cycle */
                    UPDATE analysis_job_requests
                    SET outbound_call_cycles=outbound_call_cycles+1
                    WHERE job_id=:job_id AND outbound_call_cycles<1
                """),
                {"job_id": row.id},
            )
        return row


def _mark_job_failed(engine: Engine, job_id: str) -> None:
    with engine.begin() as connection:
        connection.execute(
            text("""/* reasoning:mark-failed */
                UPDATE jobs SET status='failed',completed_at=now(),
                  result_resource_id=NULL,safe_failure_code=NULL
                WHERE id=:job_id AND status='running'
            """),
            {"job_id": job_id},
        )


def _fallback_reason(value: str | None) -> str | None:
    aliases = {
        "call_cycle_limit": "call_limit",
        "invalid_response": "invalid_output",
    }
    result = aliases.get(value, value)
    allowed = {
        "missing_credentials",
        "timeout",
        "quota",
        "unsupported_model",
        "invalid_output",
        "verification_failed",
        "provider_unavailable",
        "call_limit",
    }
    return result if result in allowed else "provider_unavailable" if result else None


def _provider_outcome(reason: str | None) -> str:
    return {
        "timeout": "timeout",
        "quota": "quota",
        "unsupported_model": "unsupported_model",
        "invalid_output": "invalid",
        "verification_failed": "invalid",
    }.get(reason or "", "unavailable")


def _analysis_with_identity(
    analysis: VerifiedAnalysis, analysis_id: str, created_at: datetime
) -> VerifiedAnalysis:
    return analysis.model_copy(
        update={"analysis_id": analysis_id, "created_at": created_at}
    )


def _persist_run(
    engine: Engine,
    row: object,
    run: ReasoningRun,
    *,
    started_at: datetime,
    latency_ms: int,
    configured_provider_model: str,
) -> AnalysisProcessResult:
    job_id = str(row.id)  # type: ignore[attr-defined]
    incident_id = str(row.incident_id)  # type: ignore[attr-defined]
    incident_version = int(row.requested_incident_version)  # type: ignore[attr-defined]
    evidence_hash = str(row.evidence_set_hash)  # type: ignore[attr-defined]
    completed_at = datetime.now(UTC)

    with engine.begin() as connection:
        try:
            current_version = _incident_version(connection, incident_id, lock=True)
        except IncidentNotFoundError:
            connection.execute(
                text("""/* reasoning:mark-failed */
                    UPDATE jobs SET status='failed',completed_at=now(),
                      result_resource_id=NULL,safe_failure_code=NULL
                    WHERE id=:job_id AND status='running'
                """),
                {"job_id": job_id},
            )
            return AnalysisProcessResult(job_id, "failed", None, "incident_not_found")
        if current_version != incident_version:
            connection.execute(
                text("""/* reasoning:mark-failed */
                    UPDATE jobs SET status='failed',completed_at=now(),
                      result_resource_id=NULL,safe_failure_code=NULL
                    WHERE id=:job_id AND status='running'
                """),
                {"job_id": job_id},
            )
            return AnalysisProcessResult(job_id, "failed", None, "incident_version_changed")

        # Candidate/evidence rows are immutable, but the same incident version
        # could acquire new aggregate rows while a hosted call is in flight.
        # Rebuild under the incident lock and refuse to promote stale evidence.
        current_brief = _load_incident_brief(
            connection,
            incident_id,
            expected_version=incident_version,
            lock_incident=False,
        )
        if canonical_brief_sha256(current_brief) != evidence_hash:
            connection.execute(
                text("""/* reasoning:mark-failed */
                    UPDATE jobs SET status='failed',completed_at=now(),
                      result_resource_id=NULL,safe_failure_code=NULL
                    WHERE id=:job_id AND status='running'
                """),
                {"job_id": job_id},
            )
            return AnalysisProcessResult(job_id, "failed", None, "evidence_set_changed")

        cached = _load_cached_analysis(
            connection, incident_id, incident_version, evidence_hash
        )
        if cached is not None:
            status = (
                "fallback_succeeded"
                if cached.analysis_mode == "deterministic_fallback"
                else "succeeded"
            )
            connection.execute(
                text("""/* reasoning:complete-job */
                    UPDATE jobs SET status=:status,completed_at=now(),
                      result_resource_id=:analysis_id,safe_failure_code=NULL
                    WHERE id=:job_id AND status='running'
                """),
                {"job_id": job_id, "status": status, "analysis_id": cached.analysis_id},
            )
            return AnalysisProcessResult(job_id, status, cached)

        fallback_reason = _fallback_reason(run.fallback_reason)
        if run.provider_calls > 0 and run.analysis.analysis_mode == "deterministic_fallback":
            connection.execute(
                text("""/* reasoning:insert-provider-attempt */
                    INSERT INTO analysis_attempts(
                      id,incident_id,incident_version,analysis_mode,provider,provider_model,
                      prompt_template_version,evidence_set_hash,started_at,completed_at,
                      latency_ms,outbound_attempt_count,token_usage_json,outcome,
                      fallback_reason,response_hash)
                    VALUES(:id,:incident_id,:incident_version,'gemini_assisted','gemini',
                      :provider_model,:prompt_template_version,:evidence_set_hash,
                      :started_at,:completed_at,:provider_latency_ms,:outbound_attempt_count,
                      CAST(:token_usage AS jsonb),
                      :outcome,:fallback_reason,NULL)
                """),
                {
                    "id": _id("att_"),
                    "incident_id": incident_id,
                    "incident_version": incident_version,
                    "provider_model": configured_provider_model,
                    "prompt_template_version": PROMPT_TEMPLATE_VERSION,
                    "evidence_set_hash": evidence_hash,
                    "started_at": started_at,
                    "completed_at": completed_at,
                    "outbound_attempt_count": run.provider_calls,
                    "provider_latency_ms": run.provider_latency_ms,
                    "token_usage": _canonical_json(dict(run.provider_usage)),
                    "outcome": _provider_outcome(fallback_reason),
                    "fallback_reason": fallback_reason,
                },
            )

        attempt_id = _id("att_")
        analysis_id = _id("ana_")
        verification_id = _id("ver_")
        analysis = _analysis_with_identity(run.analysis, analysis_id, completed_at)
        response_hash = sha256(
            _canonical_json(analysis.model_dump(mode="json")).encode("utf-8")
        ).hexdigest()
        connection.execute(
            text("""/* reasoning:insert-attempt */
                INSERT INTO analysis_attempts(
                  id,incident_id,incident_version,analysis_mode,provider,provider_model,
                  prompt_template_version,evidence_set_hash,started_at,completed_at,
                  latency_ms,outbound_attempt_count,token_usage_json,outcome,
                  fallback_reason,response_hash)
                VALUES(:id,:incident_id,:incident_version,:analysis_mode,:provider,:provider_model,
                  :prompt_template_version,:evidence_set_hash,:started_at,:completed_at,
                  :latency_ms,:outbound_attempt_count,CAST(:token_usage AS jsonb),'succeeded',
                  :fallback_reason,:response_hash)
            """),
            {
                "id": attempt_id,
                "incident_id": incident_id,
                "incident_version": incident_version,
                "analysis_mode": analysis.analysis_mode,
                "provider": analysis.provider,
                "provider_model": analysis.provider_model,
                "prompt_template_version": PROMPT_TEMPLATE_VERSION,
                "evidence_set_hash": evidence_hash,
                "started_at": started_at,
                "completed_at": completed_at,
                "latency_ms": latency_ms,
                "outbound_attempt_count": (
                    run.provider_calls if analysis.analysis_mode == "gemini_assisted" else 0
                ),
                "token_usage": _canonical_json(
                    dict(run.provider_usage)
                    if analysis.analysis_mode == "gemini_assisted"
                    else {}
                ),
                "fallback_reason": fallback_reason,
                "response_hash": response_hash,
            },
        )
        connection.execute(
            text("""/* reasoning:insert-verification */
                INSERT INTO verification_results(
                  id,attempt_id,status,reason_codes,claim_results_json,
                  verifier_version,created_at)
                VALUES(:id,:attempt_id,'passed','[]'::jsonb,
                  CAST(:claim_results AS jsonb),'reasoning-verifier-v1',:created_at)
            """),
            {
                "id": verification_id,
                "attempt_id": attempt_id,
                "claim_results": _canonical_json(
                    [{"claim_index": index, "status": "passed"}
                     for index, _ in enumerate(analysis.claims)]
                ),
                "created_at": completed_at,
            },
        )
        connection.execute(
            text("""/* reasoning:insert-analysis */
                INSERT INTO incident_analyses(
                  id,attempt_id,incident_id,incident_version,schema_version,
                  evidence_set_hash,
                  analysis_mode,provider,provider_model,leading_hypothesis,leading_score,
                  confidence_label,claims_json,alternatives_json,recommended_actions_json,
                  limitation_codes,verification_status,verifier_version,
                  render_template_version,rendered_json,verified_at,created_at)
                VALUES(:id,:attempt_id,:incident_id,:incident_version,'reasoning-output-v2',
                  :evidence_set_hash,
                  :analysis_mode,:provider,:provider_model,:leading_hypothesis,:leading_score,
                  :confidence_label,CAST(:claims AS jsonb),CAST(:alternatives AS jsonb),
                  CAST(:actions AS jsonb),CAST(:limitations AS jsonb),'passed',
                  'reasoning-verifier-v1','reasoning-render-v1',CAST(:rendered AS jsonb),
                  :created_at,:created_at)
            """),
            {
                "id": analysis_id,
                "attempt_id": attempt_id,
                "incident_id": incident_id,
                "incident_version": incident_version,
                "evidence_set_hash": evidence_hash,
                "analysis_mode": analysis.analysis_mode,
                "provider": analysis.provider,
                "provider_model": analysis.provider_model,
                "leading_hypothesis": analysis.leading_hypothesis.value,
                "leading_score": analysis.leading_score,
                "confidence_label": analysis.confidence_label,
                "claims": _canonical_json(
                    [item.model_dump(mode="json") for item in analysis.claims]
                ),
                "alternatives": _canonical_json(
                    [item.model_dump(mode="json") for item in analysis.alternatives]
                ),
                "actions": _canonical_json(
                    [item.model_dump(mode="json") for item in analysis.recommended_actions]
                ),
                "limitations": _canonical_json(list(analysis.limitation_codes)),
                "rendered": _canonical_json(analysis.render.model_dump(mode="json")),
                "created_at": completed_at,
            },
        )
        for action, label in zip(
            analysis.recommended_actions, analysis.render.action_labels, strict=True
        ):
            connection.execute(
                text("""/* reasoning:insert-recommendation */
                    INSERT INTO recommendations(
                      id,analysis_id,action_code,hypothesis,label,evidence_ids,status,created_at)
                    VALUES(:id,:analysis_id,:action_code,:hypothesis,:label,
                      CAST(:evidence_ids AS jsonb),'open',:created_at)
                """),
                {
                    "id": _id("rec_"),
                    "analysis_id": analysis_id,
                    "action_code": action.action_code.value,
                    "hypothesis": action.hypothesis.value,
                    "label": label,
                    "evidence_ids": _canonical_json(list(action.evidence_ids)),
                    "created_at": completed_at,
                },
            )
        connection.execute(
            text("""/* reasoning:set-current-analysis */
                UPDATE incidents SET latest_analysis_id=:analysis_id,updated_at=now()
                WHERE id=:incident_id AND version=:incident_version
            """),
            {
                "analysis_id": analysis_id,
                "incident_id": incident_id,
                "incident_version": incident_version,
            },
        )
        status = (
            "fallback_succeeded"
            if analysis.analysis_mode == "deterministic_fallback"
            else "succeeded"
        )
        connection.execute(
            text("""/* reasoning:complete-job */
                UPDATE jobs SET status=:status,completed_at=now(),
                  result_resource_id=:analysis_id,safe_failure_code=NULL
                WHERE id=:job_id AND status='running'
            """),
            {"job_id": job_id, "status": status, "analysis_id": analysis_id},
        )
        return AnalysisProcessResult(job_id, status, analysis)


def process_analysis_job(
    engine: Engine, service: ReasoningService, job_id: str
) -> AnalysisProcessResult | None:
    """Claim and process one named queued reasoning job."""

    return _process_claimed(engine, service, _claim_job(engine, service, job_id))


def process_next_reasoning_job(
    engine: Engine, service: ReasoningService
) -> AnalysisProcessResult | None:
    """Claim and process the oldest queued reasoning job, if one exists."""

    return _process_claimed(engine, service, _claim_job(engine, service, None))


def recover_interrupted_reasoning_jobs(engine: Engine) -> int:
    """Requeue local jobs interrupted by an API restart.

    An enabled-provider job keeps its durable outbound-call reservation. The
    resumed worker therefore falls back deterministically instead of issuing a
    possibly duplicate hosted call.
    """

    with engine.begin() as connection:
        result = connection.execute(
            text("""/* reasoning:recover-interrupted */
                UPDATE jobs SET status='queued'
                WHERE job_type='incident_analysis' AND status='running'
            """)
        )
        return max(0, int(result.rowcount or 0))


def _process_claimed(
    engine: Engine, service: ReasoningService, row: object | None
) -> AnalysisProcessResult | None:
    if row is None:
        return None
    job_id = str(row.id)  # type: ignore[attr-defined]
    incident_id = str(row.incident_id)  # type: ignore[attr-defined]
    incident_version = int(row.requested_incident_version)  # type: ignore[attr-defined]
    try:
        brief = load_incident_brief(
            engine, incident_id, expected_version=incident_version
        )
    except (IncidentNotFoundError, IncidentVersionConflictError):
        _mark_job_failed(engine, job_id)
        return AnalysisProcessResult(job_id, "failed", None, "incident_version_changed")
    except IncidentEvidenceUnavailableError:
        _mark_job_failed(engine, job_id)
        return AnalysisProcessResult(job_id, "failed", None, "evidence_unavailable")

    if canonical_brief_sha256(brief) != str(row.evidence_set_hash):  # type: ignore[attr-defined]
        _mark_job_failed(engine, job_id)
        return AnalysisProcessResult(job_id, "failed", None, "evidence_set_changed")

    started_at = datetime.now(UTC)
    started_clock = monotonic()
    try:
        if service.settings.gemini_enabled and int(row.outbound_call_cycles) >= 1:  # type: ignore[attr-defined]
            output = deterministic_reasoning(brief, fallback=True)
            run = ReasoningRun(
                analysis=render_verified_analysis(output, brief),
                fallback_reason="call_limit",
                provider_calls=0,
                cache_hit=False,
            )
        else:
            run = service.analyze(brief)
    except Exception:
        _mark_job_failed(engine, job_id)
        return AnalysisProcessResult(job_id, "failed", None, "reasoning_runtime_failed")
    latency_ms = max(0, int((monotonic() - started_clock) * 1000))
    return _persist_run(
        engine,
        row,
        run,
        started_at=started_at,
        latency_ms=latency_ms,
        configured_provider_model=service.settings.gemini_model,
    )
