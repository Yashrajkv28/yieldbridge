"""Closed public routes for deterministic operational analytics."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_serializer
from sqlalchemy import text
from sqlalchemy.engine import Engine

from yieldbridge_api.analytics_runtime import (
    INPUT_UNITS,
    OUTCOME_UNITS,
    OperationalCorrelation,
    compute_operational_correlation,
    load_operational_snapshot,
    persist_operational_correlation,
)
from yieldbridge_api.api.routes.simulations import AuthorizationContext, simulation_authorization
from yieldbridge_api.reasoning.models import VerifiedAnalysis
from yieldbridge_api.reasoning_runtime import load_cached_analysis


router = APIRouter(tags=["analytics"])


def _rfc3339(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _query_utc(value: datetime, field_name: str) -> datetime:
    if value.tzinfo is None:
        raise HTTPException(
            422,
            detail={"code": "invalid_window", "message": f"{field_name} must include a UTC offset"},
        )
    return value.astimezone(UTC)


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_serializer("*", check_fields=False)
    def serialize_datetimes(self, value: object) -> object:
        return _rfc3339(value) if isinstance(value, datetime) else value


class KpiValueResponse(ClosedModel):
    metric: Literal[
        "overall_yield", "first_pass_yield", "throughput", "station_utilization",
        "active_incidents", "site_yield", "electrical_reject_rate",
    ]
    value: float | None
    unit: Literal["ratio", "devices_per_sim_hour", "count"]
    numerator: float | None
    denominator: float | None
    data_status: Literal["available", "insufficient_data"]
    definition_version: Literal["kpi-v1"] = "kpi-v1"


class KpiOverview(ClosedModel):
    run_id: str | None
    window_start: datetime | None
    window_end: datetime | None
    values: list[KpiValueResponse]
    simulated: Literal[True] = True


class CorrelationInput(ClosedModel):
    station_id: Literal["PKG-01", "PKG-02", "TST-01", "TST-02"]
    measurement_name: str
    unit: str


class CorrelationOutcome(ClosedModel):
    metric: Literal[
        "failure_indicator", "leakage_current_ua", "on_resistance_mohm",
        "thermal_resistance_c_per_w",
    ]
    unit: str


class CorrelationFilters(ClosedModel):
    lot_ids: list[str]
    site_ids: list[int]


class CorrelationResult(ClosedModel):
    run_id: str
    input: CorrelationInput
    outcome: CorrelationOutcome
    method: Literal["pearson", "spearman"]
    coefficient: float | None = Field(ge=-1, le=1)
    p_value: float | None = Field(ge=0, le=1)
    sample_size: int = Field(ge=0)
    window_start: datetime
    window_end: datetime
    filters: CorrelationFilters
    data_status: Literal["available", "insufficient_data"]
    method_version: Literal["correlation-v1"] = "correlation-v1"
    evidence_id: str | None
    evidence_version: int | None
    simulated: Literal[True] = True


class EvidenceResponse(ClosedModel):
    evidence_id: str
    incident_id: str
    incident_version: int
    evidence_type: Literal["temporal", "population", "association", "signature", "data_quality"]
    metric_key: str
    value: float | str | bool
    unit: str | None
    window_start: datetime
    window_end: datetime
    sample_size: int
    method_version: str
    simulated: Literal[True] = True


class CandidateComponentsResponse(ClosedModel):
    temporal_precedence: float = Field(ge=0, le=1)
    affected_population_match: float = Field(ge=0, le=1)
    statistical_association: float = Field(ge=0, le=1)
    fault_signature_match: float = Field(ge=0, le=1)
    data_quality_score: float = Field(ge=0, le=1)


class CandidateResponse(ClosedModel):
    hypothesis: Literal[
        "PKG_ALIGNMENT_DRIFT", "HANDLER_CONTACT_DEGRADATION",
        "HANDLER_THERMAL_INSTABILITY", "TESTER_CALIBRATION_OFFSET",
        "UPSTREAM_LOT_QUALITY", "INSUFFICIENT_EVIDENCE",
    ]
    score: float = Field(ge=0, le=1)
    score_version: Literal["candidate-score-v1"] = "candidate-score-v1"
    confidence_label: Literal["strongly_supported", "possible", "insufficient_evidence"]
    components: CandidateComponentsResponse
    evidence_ids: list[str]


class IncidentSummary(ClosedModel):
    incident_id: str
    run_id: str
    version: int = Field(ge=1, le=9_007_199_254_740_991)
    title_key: str
    severity: Literal["info", "warning", "critical"]
    status: Literal["open", "acknowledged", "monitoring", "resolved", "closed"]
    window_start: datetime
    window_end: datetime
    affected_count: int = Field(ge=0)
    affected_lot_ids: list[str]
    affected_site_ids: list[int]
    latest_analysis_id: str | None
    simulated: Literal[True] = True


class IncidentPage(ClosedModel):
    items: list[IncidentSummary]
    next_cursor: str | None


class IncidentDetail(ClosedModel):
    incident: IncidentSummary
    evidence: list[EvidenceResponse]
    candidates: list[CandidateResponse]
    analysis: VerifiedAnalysis | None = None
    allowed_transitions: list[Literal["open", "acknowledged", "monitoring", "resolved", "closed"]]
    simulated: Literal[True] = True


def _engine(request: Request) -> Engine:
    engine = getattr(request.app.state, "public_engine", None)
    if engine is None:
        raise HTTPException(503, detail={"code": "not_ready", "message": "Database unavailable"})
    return engine


def _json_array(value: object) -> list[object]:
    if value is None:
        return []
    if isinstance(value, str):
        parsed = json.loads(value)
        return parsed if isinstance(parsed, list) else []
    return list(value)  # type: ignore[arg-type]


def _incident(row: object) -> IncidentSummary:
    return IncidentSummary(
        incident_id=row.id,
        run_id=row.run_id,
        version=row.version,
        title_key=row.title_key,
        severity=row.severity,
        status=row.status,
        window_start=row.window_start,
        window_end=row.window_end,
        affected_count=row.affected_count,
        affected_lot_ids=[str(item) for item in _json_array(row.affected_lot_ids)],
        affected_site_ids=[int(item) for item in _json_array(row.affected_site_ids)],
        latest_analysis_id=row.latest_analysis_id,
    )


def _correlation_response(value: OperationalCorrelation) -> CorrelationResult:
    return CorrelationResult(
        run_id=value.run_id,
        input=CorrelationInput(
            station_id=value.station_id,  # type: ignore[arg-type]
            measurement_name=value.measurement_name,
            unit=value.input_unit,
        ),
        outcome=CorrelationOutcome(
            metric=value.outcome_metric,  # type: ignore[arg-type]
            unit=value.outcome_unit,
        ),
        method=value.method,
        coefficient=value.coefficient,
        p_value=value.p_value,
        sample_size=value.sample_size,
        window_start=value.window_start,
        window_end=value.window_end,
        filters=CorrelationFilters(lot_ids=list(value.lot_ids), site_ids=list(value.site_ids)),
        data_status=value.data_status,
        evidence_id=value.evidence_id,
        evidence_version=value.evidence_version,
    )


@router.get("/kpis/overview", response_model=KpiOverview)
def kpi_overview(
    request: Request,
    run_id: str | None = None,
    from_: datetime | None = Query(default=None, alias="from"),
    to: datetime | None = None,
    _: AuthorizationContext = Depends(simulation_authorization),
) -> KpiOverview:
    if (from_ is None) != (to is None):
        raise HTTPException(422, detail={"code": "invalid_window", "message": "from and to are required together"})
    if from_ is not None and to is not None:
        from_, to = _query_utc(from_, "from"), _query_utc(to, "to")
        if from_ > to:
            raise HTTPException(422, detail={"code": "invalid_window", "message": "from must not exceed to"})
    engine = _engine(request)
    with engine.connect() as connection:
        selected_run = run_id
        if selected_run is None:
            selected_run = connection.execute(text("""/* analytics-api:latest-run */
                SELECT id FROM simulation_runs ORDER BY created_at DESC,id DESC LIMIT 1
            """)).scalar_one_or_none()
        if selected_run is None:
            return KpiOverview(run_id=None, window_start=None, window_end=None, values=[])
        params: dict[str, object] = {"run_id": selected_run}
        window_filter = ""
        if from_ is not None and to is not None:
            window_filter = " AND window_start>=:from_time AND window_end<=:to_time"
            params.update({"from_time": from_, "to_time": to})
        window = connection.execute(text("""/* analytics-api:kpi-window */
            SELECT window_start,window_end FROM kpi_snapshots
            WHERE run_id=:run_id
        """ + window_filter + " ORDER BY window_end DESC,window_start DESC LIMIT 1"), params).first()
        if window is None:
            return KpiOverview(run_id=str(selected_run), window_start=None, window_end=None, values=[])
        params.update({"window_start": window.window_start, "window_end": window.window_end})
        rows = connection.execute(text("""/* analytics-api:kpi-values */
            SELECT metric_name,numerator,denominator,value,definition_version,group_dimension,group_value
            FROM kpi_snapshots WHERE run_id=:run_id AND window_start=:window_start
              AND window_end=:window_end AND group_dimension='all'
            ORDER BY metric_name,group_dimension,group_value NULLS FIRST
        """), params).all()
    unit_by_metric = {
        "throughput": "devices_per_sim_hour",
        "active_incidents": "count",
    }
    return KpiOverview(
        run_id=str(selected_run),
        window_start=window.window_start,
        window_end=window.window_end,
        values=[
            KpiValueResponse(
                metric=row.metric_name,
                value=row.value,
                unit=unit_by_metric.get(row.metric_name, "ratio"),
                numerator=row.numerator,
                denominator=row.denominator,
                data_status="available" if row.value is not None else "insufficient_data",
                definition_version=row.definition_version,
            )
            for row in rows
        ],
    )


@router.get("/analytics/correlations", response_model=CorrelationResult)
def correlation(
    request: Request,
    run_id: str,
    station_id: Literal["PKG-01", "PKG-02", "TST-01", "TST-02"],
    measurement_name: str,
    outcome: Literal[
        "failure_indicator", "leakage_current_ua", "on_resistance_mohm",
        "thermal_resistance_c_per_w",
    ],
    method: Literal["pearson", "spearman"],
    from_: datetime = Query(alias="from"),
    to: datetime = Query(),
    lot_id: list[str] = Query(default=[]),
    site_id: list[int] = Query(default=[]),
    _: AuthorizationContext = Depends(simulation_authorization),
) -> CorrelationResult:
    start, end = _query_utc(from_, "from"), _query_utc(to, "to")
    if start > end or end - start > timedelta(hours=24):
        raise HTTPException(422, detail={"code": "invalid_window", "message": "Window must be ordered and at most 24 hours"})
    if (station_id, measurement_name) not in INPUT_UNITS or outcome not in OUTCOME_UNITS:
        raise HTTPException(422, detail={"code": "invalid_measurement", "message": "Unregistered measurement or outcome"})
    if any(value not in {1, 2, 3, 4} for value in site_id):
        raise HTTPException(422, detail={"code": "invalid_site", "message": "site_id must be 1..4"})
    engine = _engine(request)
    snapshot = load_operational_snapshot(engine, run_id)
    if snapshot is None:
        raise HTTPException(404, detail={"code": "not_found", "message": "Simulation run not found"})
    value = compute_operational_correlation(
        snapshot,
        station_id=station_id,
        measurement_name=measurement_name,
        outcome_metric=outcome,
        method=method,
        window_start=start,
        window_end=end,
        lot_ids=lot_id,
        site_ids=site_id,
    )
    persist_operational_correlation(engine, value)
    return _correlation_response(value)


INCIDENT_SELECT = """
    SELECT id,run_id,version,title_key,severity,status,window_start,window_end,
           affected_count,affected_lot_ids,affected_site_ids,latest_analysis_id
    FROM incidents
"""


@router.get("/incidents", response_model=IncidentPage)
def incidents(
    request: Request,
    run_id: str | None = None,
    status: Literal["open", "acknowledged", "monitoring", "resolved", "closed"] | None = None,
    severity: Literal["info", "warning", "critical"] | None = None,
    cursor: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    _: AuthorizationContext = Depends(simulation_authorization),
) -> IncidentPage:
    conditions: list[str] = []
    params: dict[str, object] = {"limit": limit + 1}
    for field, value in (("run_id", run_id), ("status", status), ("severity", severity)):
        if value is not None:
            conditions.append(f"{field}=:{field}")
            params[field] = value
    if cursor is not None:
        conditions.append("(created_at,id) < (SELECT created_at,id FROM incidents WHERE id=:cursor)")
        params["cursor"] = cursor
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    with _engine(request).connect() as connection:
        rows = connection.execute(
            text(INCIDENT_SELECT + where + " ORDER BY created_at DESC,id DESC LIMIT :limit"), params
        ).all()
    return IncidentPage(
        items=[_incident(row) for row in rows[:limit]],
        next_cursor=rows[limit - 1].id if len(rows) > limit else None,
    )


ALLOWED_TRANSITIONS: dict[str, list[str]] = {
    "open": ["acknowledged"],
    "acknowledged": ["monitoring", "open"],
    "monitoring": ["resolved", "open"],
    "resolved": ["closed", "open"],
    "closed": [],
}


@router.get("/incidents/{incident_id}", response_model=IncidentDetail)
def incident_detail(
    incident_id: str,
    request: Request,
    _: AuthorizationContext = Depends(simulation_authorization),
) -> IncidentDetail:
    with _engine(request).connect() as connection:
        row = connection.execute(
            text(INCIDENT_SELECT + " WHERE id=:incident_id"), {"incident_id": incident_id}
        ).first()
        if row is None:
            raise HTTPException(404, detail={"code": "not_found", "message": "Incident not found"})
        evidence_rows = connection.execute(text("""/* analytics-api:incident-evidence */
            SELECT id,evidence_type,metric_key,value_json,unit,window_start,window_end,
                   sample_size,method_version
            FROM analytical_evidence
            WHERE incident_id=:incident_id AND incident_version=:incident_version
              AND owner_type='incident'
            ORDER BY evidence_type,id
        """), {"incident_id": incident_id, "incident_version": row.version}).all()
        candidate_rows = connection.execute(text("""/* analytics-api:incident-candidates */
            SELECT hypothesis,score,score_version,confidence_label,temporal_precedence,
                   affected_population_match,statistical_association,fault_signature_match,
                   data_quality_score,evidence_ids
            FROM candidate_scores
            WHERE incident_id=:incident_id AND incident_version=:incident_version
            ORDER BY score DESC,
              CASE hypothesis
                WHEN 'PKG_ALIGNMENT_DRIFT' THEN 1
                WHEN 'HANDLER_CONTACT_DEGRADATION' THEN 2
                WHEN 'HANDLER_THERMAL_INSTABILITY' THEN 3
                WHEN 'TESTER_CALIBRATION_OFFSET' THEN 4
                WHEN 'UPSTREAM_LOT_QUALITY' THEN 5
                ELSE 6
              END
        """), {"incident_id": incident_id, "incident_version": row.version}).all()
    evidence = []
    for item in evidence_rows:
        raw = item.value_json
        value = json.loads(raw) if isinstance(raw, str) else raw
        evidence.append(EvidenceResponse(
            evidence_id=item.id,
            incident_id=incident_id,
            incident_version=row.version,
            evidence_type=item.evidence_type,
            metric_key=item.metric_key,
            value=value,
            unit=item.unit,
            window_start=item.window_start,
            window_end=item.window_end,
            sample_size=item.sample_size,
            method_version=item.method_version,
        ))
    candidates = [
        CandidateResponse(
            hypothesis=item.hypothesis,
            score=item.score,
            score_version=item.score_version,
            confidence_label=item.confidence_label,
            components=CandidateComponentsResponse(
                temporal_precedence=item.temporal_precedence,
                affected_population_match=item.affected_population_match,
                statistical_association=item.statistical_association,
                fault_signature_match=item.fault_signature_match,
                data_quality_score=item.data_quality_score,
            ),
            evidence_ids=[str(value) for value in _json_array(item.evidence_ids)],
        )
        for item in candidate_rows
    ]
    return IncidentDetail(
        incident=_incident(row),
        evidence=evidence,
        candidates=candidates,
        analysis=load_cached_analysis(_engine(request), incident_id, incident_version=row.version),
        allowed_transitions=ALLOWED_TRANSITIONS[row.status],  # type: ignore[arg-type]
    )
