"""Public-only operational reads and atomic simulated incident decisions.

This module deliberately accepts only the ordinary application engine.  It has no
private-schema imports or truth-engine seam.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_serializer
from sqlalchemy import text
from sqlalchemy.engine import Engine

from yieldbridge_api.analytics_runtime import (
    ANALYTICS_QUERY_VERSION,
    incident_candidate_identity,
    incident_evidence_identity,
)
from yieldbridge_api.commands import append_audit, append_outbox
from yieldbridge_api.reasoning.models import SafeActionCode


StationId = Literal["PKG-01", "PKG-02", "TST-01", "TST-02"]
StationState = Literal["idle", "running", "warning", "stopped", "maintenance"]
IncidentStatus = Literal["open", "acknowledged", "monitoring", "resolved", "closed"]
Role = Literal["operator", "engineer", "admin", "auditor"]

STATION_MEASUREMENTS: dict[str, dict[str, str]] = {
    "PKG-01": {
        "alignment_error_um": "um", "bond_force_n": "N",
        "stage_temperature_c": "degC", "placement_time_ms": "ms",
        "vision_confidence": "1", "vacuum_pressure_kpa": "kPa_gauge",
        "cycle_time_ms": "ms", "die_visual_score": "score_0_100",
    },
    "PKG-02": {
        "bond_force_n": "N", "ultrasonic_energy_au": "arbitrary_unit",
        "bond_time_ms": "ms", "loop_height_um": "um",
        "pull_strength_estimate_n": "N", "inspection_score": "score_0_100",
        "cycle_time_ms": "ms",
    },
    "TST-01": {
        "chamber_temperature_c": "degC", "socket_contact_resistance_mohm": "mohm",
        "index_time_ms": "ms", "device_position_error_um": "um",
        "jam_count": "count", "temperature_soak_time_s": "s", "cycle_time_ms": "ms",
    },
    "TST-02": {
        "breakdown_voltage_v": "V", "leakage_current_ua": "uA",
        "on_resistance_mohm": "mohm", "forward_voltage_v": "V",
        "thermal_resistance_c_per_w": "degC/W", "test_duration_ms": "ms",
    },
}

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "open": frozenset({"acknowledged"}),
    "acknowledged": frozenset({"monitoring", "open"}),
    "monitoring": frozenset({"resolved", "open"}),
    "resolved": frozenset({"closed", "open"}),
    "closed": frozenset(),
}

ACTION_STATIONS: dict[SafeActionCode, frozenset[str]] = {
    SafeActionCode.SIM_INSPECT_ALIGNMENT_TREND: frozenset({"PKG-01"}),
    SafeActionCode.SIM_RECALIBRATE_AND_REPLAY: frozenset({"PKG-01"}),
    SafeActionCode.SIM_ISOLATE_SITE_AND_RETEST: frozenset({"TST-01"}),
    SafeActionCode.SIM_RECORD_CONTACT_INSPECTION: frozenset({"TST-01"}),
    SafeActionCode.SIM_VERIFY_CHAMBER_CONTROL: frozenset({"TST-01"}),
    SafeActionCode.SIM_VERIFY_SOAK_DURATION: frozenset({"TST-01"}),
    SafeActionCode.SIM_COLLECT_MORE_EVIDENCE: frozenset(STATION_MEASUREMENTS),
}

SAFE_AUDIT_DETAIL_KEYS = frozenset({
    "action_code", "analysis_mode", "command_type", "command_version",
    "evaluation_override_used", "health", "lease_generation", "mode", "note",
    "outcome_recorded", "previous_status", "provider", "simulated", "station_id",
    "target_status",
})
FORBIDDEN_AUDIT_FRAGMENTS = (
    "scenario", "true_cause", "truth", "fault_start", "fault_end", "private_config",
    "formula_id", "authorization", "password", "secret", "api_key", "token",
)


def _rfc3339(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_serializer("*", check_fields=False)
    def serialize_datetimes(self, value: object) -> object:
        return _rfc3339(value) if isinstance(value, datetime) else value


class Measurement(ClosedModel):
    name: str
    value: float | None
    unit: str
    quality: Literal["valid", "anomalous", "missing"]
    event_timestamp: datetime | None


class FactorySummary(ClosedModel):
    factory_id: Literal["SIM-FAB-01"]
    name: str
    current_run_id: str | None
    station_count: Literal[4]
    simulated: Literal[True] = True


class FactoryPage(ClosedModel):
    items: list[FactorySummary]
    next_cursor: str | None


class StationSummary(ClosedModel):
    station_id: StationId
    factory_id: Literal["SIM-FAB-01"]
    route_step: int = Field(ge=1, le=4)
    display_name: str
    station_type: Literal["die_bonder", "wire_bonder", "test_handler", "electrical_tester"]
    state: StationState
    config_version: str
    latest_measurements: list[Measurement]
    last_event_at: datetime | None
    simulated: Literal[True] = True


class StationPage(ClosedModel):
    items: list[StationSummary]
    next_cursor: str | None


class TelemetryPoint(ClosedModel):
    event_id: str
    station_id: StationId
    device_id: str | None
    lot_id: str | None
    site_id: int | None = Field(default=None, ge=1, le=4)
    sequence_number: int = Field(ge=0, le=9_007_199_254_740_991)
    measurement: Measurement
    simulated: Literal[True] = True


class TelemetryPage(ClosedModel):
    items: list[TelemetryPoint]
    next_cursor: str | None


class AuditEntry(ClosedModel):
    audit_id: str
    actor_user_id: str | None
    actor_role: str | None
    action: str
    resource_type: str
    resource_id: str
    request_id: str
    before_version: int | None
    after_version: int | None
    occurred_at: datetime
    details: dict[str, str | int | float | bool | None]
    entry_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


class AuditPage(ClosedModel):
    items: list[AuditEntry]
    next_cursor: str | None


class QuarantineEntry(ClosedModel):
    quarantine_id: str
    received_at: datetime
    topic: str
    raw_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    event_id_if_parseable: str | None
    reason_code: str
    redacted_excerpt: str | None
    resolution_status: Literal["open", "reviewed"]


class QuarantinePage(ClosedModel):
    items: list[QuarantineEntry]
    next_cursor: str | None


class UserReference(ClosedModel):
    id: str
    username: str
    role: Role


class MaintenanceEvent(ClosedModel):
    maintenance_id: str
    run_id: str
    incident_id: str
    station_id: StationId
    incident_version: int = Field(ge=1, le=9_007_199_254_740_991)
    action_code: SafeActionCode
    notes: str | None
    outcome_code: str | None
    recorded_by: UserReference
    recorded_at: datetime
    audit_id: str
    simulated: Literal[True] = True


class MaintenancePage(ClosedModel):
    items: list[MaintenanceEvent]
    next_cursor: str | None


class IncidentSummary(ClosedModel):
    incident_id: str
    run_id: str
    version: int = Field(ge=1, le=9_007_199_254_740_991)
    title_key: str
    severity: Literal["info", "warning", "critical"]
    status: IncidentStatus
    window_start: datetime
    window_end: datetime
    affected_count: int = Field(ge=0)
    affected_lot_ids: list[str]
    affected_site_ids: list[int]
    latest_analysis_id: str | None
    simulated: Literal[True] = True


class IncidentNoteResult(ClosedModel):
    incident: IncidentSummary
    audit_id: str


class OperationError(RuntimeError):
    def __init__(self, status_code: int, code: str, message: str, **details: object) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


def require_utc_window(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    if start.tzinfo is None or end.tzinfo is None:
        raise OperationError(422, "invalid_window", "from and to must include UTC offsets")
    normalized = start.astimezone(UTC), end.astimezone(UTC)
    if normalized[0] > normalized[1]:
        raise OperationError(422, "invalid_window", "from must not exceed to")
    if normalized[1] - normalized[0] > timedelta(hours=24):
        raise OperationError(422, "window_too_large", "Raw telemetry windows are limited to 24 hours")
    return normalized


def _json_array(value: object) -> list[object]:
    if value is None:
        return []
    if isinstance(value, str):
        parsed = json.loads(value)
        return parsed if isinstance(parsed, list) else []
    return list(value)  # type: ignore[arg-type]


def _json_object(value: object) -> dict[str, object]:
    if value is None:
        return {}
    if isinstance(value, str):
        parsed = json.loads(value)
        return parsed if isinstance(parsed, dict) else {}
    return dict(value)  # type: ignore[arg-type]


def sanitize_audit_details(value: object) -> dict[str, str | int | float | bool | None]:
    raw = _json_object(value)
    safe: dict[str, str | int | float | bool | None] = {}
    for key, item in raw.items():
        lowered = key.lower()
        if key not in SAFE_AUDIT_DETAIL_KEYS or any(part in lowered for part in FORBIDDEN_AUDIT_FRAGMENTS):
            continue
        if item is None or isinstance(item, (int, float, bool)):
            safe[key] = item
        elif isinstance(item, str):
            safe[key] = (
                "[redacted]"
                if any(part in item.lower() for part in FORBIDDEN_AUDIT_FRAGMENTS)
                else item
            )
    return safe


def _station_measurements(connection: object, station_id: str) -> tuple[list[Measurement], datetime | None]:
    rows = connection.execute(text("""/* stage5:station-latest-measurements */
        SELECT DISTINCT ON (t.measurement_name)
          t.measurement_name,t.value,t.unit,t.quality,t.event_timestamp
        FROM telemetry t WHERE t.station_id=:station_id
        ORDER BY t.measurement_name,t.event_timestamp DESC,t.id DESC
    """), {"station_id": station_id}).all()
    last_event_at = connection.execute(text("""/* stage5:station-last-event */
        SELECT max(event_timestamp) FROM accepted_events WHERE station_id=:station_id
    """), {"station_id": station_id}).scalar_one_or_none()
    return ([Measurement(
        name=row.measurement_name, value=row.value, unit=row.unit,
        quality=row.quality, event_timestamp=row.event_timestamp,
    ) for row in rows], last_event_at)


def _station(connection: object, row: object) -> StationSummary:
    measurements, last_event_at = _station_measurements(connection, row.id)
    return StationSummary(
        station_id=row.id, factory_id=row.factory_id, route_step=row.route_step,
        display_name=row.display_name, station_type=row.station_type, state=row.state,
        config_version=row.config_version, latest_measurements=measurements,
        last_event_at=last_event_at,
    )


def list_factories(engine: Engine, *, cursor: str | None, limit: int) -> FactoryPage:
    params: dict[str, object] = {"limit": limit + 1}
    cursor_sql = ""
    if cursor is not None:
        cursor_sql = " WHERE f.id>:cursor"
        params["cursor"] = cursor
    with engine.connect() as connection:
        rows = connection.execute(text("""/* stage5:list-factories */
            SELECT f.id,f.name,
              (SELECT r.id FROM simulation_runs r WHERE r.factory_id=f.id
               AND r.state IN ('provisioning','running','paused')
               ORDER BY r.created_at DESC,r.id DESC LIMIT 1) AS current_run_id,
              (SELECT count(*) FROM stations s WHERE s.factory_id=f.id) AS station_count
            FROM factories f
        """ + cursor_sql + " ORDER BY f.id LIMIT :limit"), params).all()
    items = [FactorySummary(
        factory_id=row.id, name=row.name, current_run_id=row.current_run_id,
        station_count=row.station_count,
    ) for row in rows[:limit]]
    return FactoryPage(items=items, next_cursor=rows[limit - 1].id if len(rows) > limit else None)


def list_stations(
    engine: Engine, *, factory_id: str | None, state: str | None, cursor: str | None, limit: int,
) -> StationPage:
    conditions: list[str] = []
    params: dict[str, object] = {"limit": limit + 1}
    for name, value in (("factory_id", factory_id), ("state", state)):
        if value is not None:
            conditions.append(f"{name}=:{name}")
            params[name] = value
    if cursor is not None:
        conditions.append("id>:cursor")
        params["cursor"] = cursor
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    with engine.connect() as connection:
        rows = connection.execute(text("""/* stage5:list-stations */
            SELECT id,factory_id,route_step,display_name,station_type,state,config_version
            FROM stations
        """ + where + " ORDER BY route_step,id LIMIT :limit"), params).all()
        items = [_station(connection, row) for row in rows[:limit]]
    return StationPage(items=items, next_cursor=rows[limit - 1].id if len(rows) > limit else None)


def get_station(engine: Engine, station_id: str) -> StationSummary | None:
    with engine.connect() as connection:
        row = connection.execute(text("""/* stage5:get-station */
            SELECT id,factory_id,route_step,display_name,station_type,state,config_version
            FROM stations WHERE id=:station_id
        """), {"station_id": station_id}).first()
        return _station(connection, row) if row is not None else None


def station_telemetry(
    engine: Engine, *, station_id: str, start: datetime, end: datetime,
    measurement: str | None, site_id: int | None, cursor: str | None, limit: int,
) -> TelemetryPage:
    start, end = require_utc_window(start, end)
    if station_id not in STATION_MEASUREMENTS:
        raise OperationError(404, "not_found", "Station not found")
    if measurement is not None and measurement not in STATION_MEASUREMENTS[station_id]:
        raise OperationError(422, "invalid_measurement", "Measurement is not registered for this station")
    conditions = ["t.station_id=:station_id", "t.event_timestamp>=:from_time", "t.event_timestamp<=:to_time"]
    params: dict[str, object] = {
        "station_id": station_id, "from_time": start, "to_time": end, "limit": limit + 1,
    }
    if measurement is not None:
        conditions.append("t.measurement_name=:measurement")
        params["measurement"] = measurement
    if site_id is not None:
        conditions.append("t.site_id=:site_id")
        params["site_id"] = site_id
    if cursor is not None:
        conditions.append("(t.event_timestamp,t.id) < (SELECT event_timestamp,id FROM telemetry WHERE id=:cursor)")
        params["cursor"] = cursor
    with engine.connect() as connection:
        station_exists = connection.execute(
            text("SELECT 1 FROM stations WHERE id=:station_id"), {"station_id": station_id}
        ).scalar_one_or_none()
        if station_exists is None:
            raise OperationError(404, "not_found", "Station not found")
        rows = connection.execute(text("""/* stage5:station-telemetry */
            SELECT t.id AS telemetry_id,t.source_event_id,t.station_id,t.device_id,t.lot_id,t.site_id,
                   t.measurement_name,t.value,t.unit,t.quality,t.event_timestamp,a.sequence_number
            FROM telemetry t JOIN accepted_events a ON a.event_id=t.source_event_id
            WHERE """ + " AND ".join(conditions) + " ORDER BY t.event_timestamp DESC,t.id DESC LIMIT :limit"), params).all()
    items = [TelemetryPoint(
        event_id=row.source_event_id, station_id=row.station_id, device_id=row.device_id,
        lot_id=row.lot_id, site_id=row.site_id, sequence_number=row.sequence_number,
        measurement=Measurement(name=row.measurement_name, value=row.value, unit=row.unit,
                                quality=row.quality, event_timestamp=row.event_timestamp),
    ) for row in rows[:limit]]
    return TelemetryPage(
        items=items,
        next_cursor=rows[limit - 1].telemetry_id if len(rows) > limit else None,
    )


def list_audit(
    engine: Engine, *, actor_user_id: str | None, action: str | None,
    resource_type: str | None, resource_id: str | None, cursor: str | None, limit: int,
) -> AuditPage:
    conditions: list[str] = []
    params: dict[str, object] = {"limit": limit + 1}
    for name, value in (("actor_user_id", actor_user_id), ("action", action),
                        ("resource_type", resource_type), ("resource_id", resource_id)):
        if value is not None:
            conditions.append(f"{name}=:{name}")
            params[name] = value
    if cursor is not None:
        conditions.append("(occurred_at,id)<(SELECT occurred_at,id FROM audit_logs WHERE id=:cursor)")
        params["cursor"] = cursor
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    with engine.connect() as connection:
        rows = connection.execute(text("""/* stage5:list-audit */
            SELECT id,actor_user_id,actor_role,action,resource_type,resource_id,request_id,
                   before_version,after_version,occurred_at,details_json,entry_hash
            FROM audit_logs
        """ + where + " ORDER BY occurred_at DESC,id DESC LIMIT :limit"), params).all()
    return AuditPage(items=[AuditEntry(
        audit_id=row.id, actor_user_id=row.actor_user_id, actor_role=row.actor_role,
        action=row.action, resource_type=row.resource_type, resource_id=row.resource_id,
        request_id=row.request_id, before_version=row.before_version, after_version=row.after_version,
        occurred_at=row.occurred_at, details=sanitize_audit_details(row.details_json), entry_hash=row.entry_hash,
    ) for row in rows[:limit]], next_cursor=rows[limit - 1].id if len(rows) > limit else None)


def _safe_excerpt(value: str | None) -> str | None:
    if value is None:
        return None
    lowered = value.lower()
    if any(fragment in lowered for fragment in FORBIDDEN_AUDIT_FRAGMENTS):
        return "[redacted]"
    return value[:300]


def list_quarantine(
    engine: Engine, *, reason_code: str | None, resolution_status: str | None,
    cursor: str | None, limit: int,
) -> QuarantinePage:
    conditions: list[str] = []
    params: dict[str, object] = {"limit": limit + 1}
    for name, value in (("reason_code", reason_code), ("resolution_status", resolution_status)):
        if value is not None:
            conditions.append(f"{name}=:{name}")
            params[name] = value
    if cursor is not None:
        conditions.append("(received_at,id)<(SELECT received_at,id FROM quarantined_events WHERE id=:cursor)")
        params["cursor"] = cursor
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    with engine.connect() as connection:
        rows = connection.execute(text("""/* stage5:list-quarantine */
            SELECT id,received_at,topic,raw_sha256,event_id_if_parseable,reason_code,
                   redacted_excerpt,resolution_status
            FROM quarantined_events
        """ + where + " ORDER BY received_at DESC,id DESC LIMIT :limit"), params).all()
    return QuarantinePage(items=[QuarantineEntry(
        quarantine_id=row.id, received_at=row.received_at, topic=row.topic,
        raw_sha256=row.raw_sha256, event_id_if_parseable=row.event_id_if_parseable,
        reason_code=row.reason_code, redacted_excerpt=_safe_excerpt(row.redacted_excerpt),
        resolution_status=row.resolution_status,
    ) for row in rows[:limit]], next_cursor=rows[limit - 1].id if len(rows) > limit else None)


INCIDENT_COLUMNS = """
    id,run_id,version,title_key,severity,status,window_start,window_end,affected_count,
    affected_lot_ids,affected_site_ids,latest_analysis_id
"""


def incident_summary(row: object) -> IncidentSummary:
    return IncidentSummary(
        incident_id=row.id, run_id=row.run_id, version=row.version,
        title_key=row.title_key, severity=row.severity, status=row.status,
        window_start=row.window_start, window_end=row.window_end,
        affected_count=row.affected_count,
        affected_lot_ids=[str(item) for item in _json_array(row.affected_lot_ids)],
        affected_site_ids=[int(item) for item in _json_array(row.affected_site_ids)],
        latest_analysis_id=row.latest_analysis_id,
    )


def _locked_incident(connection: object, incident_id: str) -> object:
    row = connection.execute(text(f"""/* stage5:lock-incident */
        SELECT {INCIDENT_COLUMNS} FROM incidents WHERE id=:incident_id FOR UPDATE
    """), {"incident_id": incident_id}).first()
    if row is None:
        raise OperationError(404, "not_found", "Incident not found")
    return row


def _check_version(row: object, expected_version: int) -> None:
    if row.version != expected_version:
        raise OperationError(
            409, "stale_version", "Incident version is stale", current_version=row.version,
        )


def _updated_incident(connection: object, incident_id: str) -> IncidentSummary:
    row = connection.execute(text(f"""/* stage5:updated-incident */
        SELECT {INCIDENT_COLUMNS} FROM incidents WHERE id=:incident_id
    """), {"incident_id": incident_id}).one()
    return incident_summary(row)


def _copy_incident_snapshot(
    connection: object, *, incident_id: str, from_version: int, to_version: int,
) -> None:
    """Carry immutable operational evidence into the next workflow version.

    Incident versions are complete snapshots, not merely counters.  A workflow
    mutation invalidates the old analysis but does not invalidate the accepted
    operational evidence or deterministic candidate scores that analysis was
    based on.  These insert-only copies keep the new current version readable
    and eligible for a fresh analysis without modifying historical rows.

    Deliberately omit ``ON CONFLICT``: a pre-existing target-version ownership
    row indicates an integrity/concurrency error and must roll back the entire
    note, transition, or maintenance transaction.
    """

    if to_version != from_version + 1:
        raise ValueError("incident snapshot versions must advance by exactly one")
    params = {
        "incident_id": incident_id,
        "from_version": from_version,
        "to_version": to_version,
    }
    connection.execute(text("""/* stage5:copy-incident-signals */
        INSERT INTO incident_signals(incident_id,incident_version,signal_id)
        SELECT incident_id,:to_version,signal_id
        FROM incident_signals
        WHERE incident_id=:incident_id AND incident_version=:from_version
    """), params)
    candidates = connection.execute(text("""/* stage5:load-current-candidates */
        SELECT id,hypothesis,temporal_precedence,affected_population_match,
          statistical_association,fault_signature_match,data_quality_score,score,
          score_version,confidence_label,evidence_ids,method_metadata,computed_at
        FROM candidate_scores
        WHERE incident_id=:incident_id AND incident_version=:from_version
        ORDER BY hypothesis,score_version
    """), params).all()
    if not candidates:
        return
    hypotheses = [str(candidate.hypothesis) for candidate in candidates]
    concrete_hypotheses = {
        "PKG_ALIGNMENT_DRIFT", "HANDLER_CONTACT_DEGRADATION",
        "HANDLER_THERMAL_INSTABILITY", "TESTER_CALIBRATION_OFFSET",
        "UPSTREAM_LOT_QUALITY",
    }
    candidate_set_complete = (
        hypotheses == ["INSUFFICIENT_EVIDENCE"]
        or (len(hypotheses) == 5 and set(hypotheses) == concrete_hypotheses)
    )
    if not candidate_set_complete:
        raise RuntimeError("current incident candidate snapshot is incomplete")
    for candidate in candidates:
        candidate_evidence = [str(item) for item in _json_array(candidate.evidence_ids)]
        if not candidate_evidence or len(candidate_evidence) != len(set(candidate_evidence)):
            raise RuntimeError("current incident candidate evidence ownership is invalid")
    owned_evidence_ids = {
        str(evidence_id)
        for candidate in candidates
        for evidence_id in _json_array(candidate.evidence_ids)
    }
    evidence_rows = connection.execute(text("""/* stage5:load-owned-evidence */
        SELECT e.id,e.evidence_version,e.run_id,e.evidence_type,e.metric_key,
          e.value_json,e.unit,e.window_start,e.window_end,e.sample_size,
          e.method_version,e.created_at,
          COALESCE((
            SELECT jsonb_agg(source_ids.accepted_event_id ORDER BY source_ids.accepted_event_id)
            FROM (
              SELECT DISTINCT s.accepted_event_id
              FROM analytical_evidence_sources s
              WHERE s.evidence_id=e.id AND s.evidence_version=e.evidence_version
            ) source_ids
          ),'[]'::jsonb) AS source_event_ids
        FROM analytical_evidence e
        WHERE e.owner_type='incident' AND e.incident_id=:incident_id
          AND e.incident_version=:from_version
          AND EXISTS(
            SELECT 1 FROM candidate_scores c
            CROSS JOIN LATERAL jsonb_array_elements_text(c.evidence_ids) owned(evidence_id)
            WHERE c.incident_id=e.incident_id
              AND c.incident_version=e.incident_version
              AND owned.evidence_id=e.id
          )
        ORDER BY e.id,e.evidence_version
    """), params).all()
    evidence_by_id = {str(row.id): row for row in evidence_rows}
    if len(evidence_by_id) != len(evidence_rows) or set(evidence_by_id) != owned_evidence_ids:
        raise RuntimeError("current incident candidate evidence ownership is incomplete")

    target_evidence_ids: dict[str, str] = {}
    for old_evidence_id in sorted(owned_evidence_ids):
        evidence = evidence_by_id[old_evidence_id]
        source_event_ids = tuple(str(item) for item in _json_array(evidence.source_event_ids))
        hypothesis = str(evidence.metric_key).rsplit(".", 1)[0].upper()
        new_evidence_id, query_hash = incident_evidence_identity(
            run_id=str(evidence.run_id), incident_id=incident_id,
            incident_version=to_version, hypothesis=hypothesis,
            evidence_type=str(evidence.evidence_type),
            method_version=str(evidence.method_version),
            source_event_ids=source_event_ids,
        )
        target_evidence_ids[old_evidence_id] = new_evidence_id
        connection.execute(text("""/* stage5:insert-versioned-evidence */
            INSERT INTO analytical_evidence(
              id,evidence_version,run_id,owner_type,incident_id,incident_version,
              evidence_type,metric_key,value_json,unit,window_start,window_end,
              sample_size,method_version,query_hash,created_at)
            VALUES(:id,1,:run_id,'incident',:incident_id,:incident_version,
              :evidence_type,:metric_key,CAST(:value_json AS jsonb),:unit,
              :window_start,:window_end,:sample_size,:method_version,:query_hash,:created_at)
        """), {
            "id": new_evidence_id, "run_id": evidence.run_id,
            "incident_id": incident_id, "incident_version": to_version,
            "evidence_type": evidence.evidence_type, "metric_key": evidence.metric_key,
            "value_json": json.dumps(evidence.value_json, allow_nan=False, separators=(",", ":"), sort_keys=True),
            "unit": evidence.unit, "window_start": evidence.window_start,
            "window_end": evidence.window_end, "sample_size": evidence.sample_size,
            "method_version": evidence.method_version, "query_hash": query_hash,
            "created_at": evidence.created_at,
        })
        connection.execute(text("""/* stage5:insert-versioned-legacy-evidence */
            INSERT INTO incident_evidence(
              id,incident_id,incident_version,evidence_type,title_key,claim,value_json,
              source_query_json,source_event_ids,window_start,window_end,method_version,created_at)
            VALUES(:id,:incident_id,:incident_version,:evidence_type,:title_key,:claim,
              CAST(:value_json AS jsonb),CAST(:source_query_json AS jsonb),
              CAST(:source_event_ids AS jsonb),:window_start,:window_end,:method_version,
              :created_at)
        """), {
            "id": new_evidence_id, "incident_id": incident_id,
            "incident_version": to_version, "evidence_type": evidence.evidence_type,
            "title_key": f"evidence.{evidence.evidence_type}",
            "claim": evidence.metric_key,
            "value_json": json.dumps(
                {"value": evidence.value_json, "unit": evidence.unit},
                allow_nan=False, separators=(",", ":"), sort_keys=True,
            ),
            "source_query_json": json.dumps({
                "query_hash": query_hash, "query_version": ANALYTICS_QUERY_VERSION,
                "source": "accepted_operational_events",
            }, separators=(",", ":"), sort_keys=True),
            "source_event_ids": json.dumps(source_event_ids, separators=(",", ":")),
            "window_start": evidence.window_start, "window_end": evidence.window_end,
            "method_version": evidence.method_version,
            "created_at": evidence.created_at,
        })
        source_rows = connection.execute(text("""/* stage5:load-evidence-sources */
            SELECT pair_index,source_role,accepted_event_id
            FROM analytical_evidence_sources
            WHERE evidence_id=:evidence_id AND evidence_version=:evidence_version
            ORDER BY pair_index,source_role,accepted_event_id
        """), {
            "evidence_id": old_evidence_id,
            "evidence_version": evidence.evidence_version,
        }).all()
        for source in source_rows:
            connection.execute(text("""/* stage5:insert-versioned-evidence-source */
                INSERT INTO analytical_evidence_sources(
                  evidence_id,evidence_version,pair_index,source_role,accepted_event_id)
                VALUES(:evidence_id,1,:pair_index,:source_role,:accepted_event_id)
            """), {
                "evidence_id": new_evidence_id, "pair_index": source.pair_index,
                "source_role": source.source_role,
                "accepted_event_id": source.accepted_event_id,
            })

    for candidate in candidates:
        evidence_ids = [
            target_evidence_ids[str(evidence_id)]
            for evidence_id in _json_array(candidate.evidence_ids)
        ]
        candidate_id = incident_candidate_identity(
            incident_id=incident_id, incident_version=to_version,
            hypothesis=str(candidate.hypothesis), score_version=str(candidate.score_version),
        )
        connection.execute(text("""/* stage5:insert-versioned-candidate */
            INSERT INTO candidate_scores(
              id,incident_id,incident_version,hypothesis,temporal_precedence,
              affected_population_match,statistical_association,fault_signature_match,
              data_quality_score,score,score_version,confidence_label,evidence_ids,
              method_metadata,computed_at)
            VALUES(:id,:incident_id,:incident_version,:hypothesis,:temporal_precedence,
              :affected_population_match,:statistical_association,:fault_signature_match,
              :data_quality_score,:score,:score_version,:confidence_label,
              CAST(:evidence_ids AS jsonb),CAST(:method_metadata AS jsonb),:computed_at)
        """), {
            "id": candidate_id, "incident_id": incident_id,
            "incident_version": to_version, "hypothesis": candidate.hypothesis,
            "temporal_precedence": candidate.temporal_precedence,
            "affected_population_match": candidate.affected_population_match,
            "statistical_association": candidate.statistical_association,
            "fault_signature_match": candidate.fault_signature_match,
            "data_quality_score": candidate.data_quality_score, "score": candidate.score,
            "score_version": candidate.score_version,
            "confidence_label": candidate.confidence_label,
            "evidence_ids": json.dumps(evidence_ids, separators=(",", ":")),
            "method_metadata": json.dumps(candidate.method_metadata, allow_nan=False,
                                           separators=(",", ":"), sort_keys=True),
            "computed_at": candidate.computed_at,
        })


def transition_incident(
    engine: Engine, *, incident_id: str, expected_version: int, target_status: str,
    note: str | None, actor_user_id: str, actor_role: str, request_id: str,
) -> IncidentSummary:
    if actor_role not in {"operator", "engineer", "admin"}:
        raise OperationError(403, "forbidden", "Role cannot perform incident transitions")
    if actor_role == "operator" and target_status != "acknowledged":
        raise OperationError(403, "forbidden", "Operator role can only acknowledge an open incident")
    with engine.begin() as connection:
        row = _locked_incident(connection, incident_id)
        _check_version(row, expected_version)
        if target_status not in ALLOWED_TRANSITIONS[row.status]:
            raise OperationError(409, "invalid_transition", "Incident transition is not allowed")
        after_version = row.version + 1
        _copy_incident_snapshot(
            connection, incident_id=incident_id,
            from_version=row.version, to_version=after_version,
        )
        connection.execute(text("""/* stage5:update-incident-transition */
            UPDATE incidents SET status=:status,version=:version,latest_analysis_id=NULL,updated_at=now(),
              acknowledged_by=CASE WHEN :status='acknowledged' THEN :actor ELSE acknowledged_by END,
              acknowledged_at=CASE WHEN :status='acknowledged' THEN now() ELSE acknowledged_at END
            WHERE id=:incident_id
        """), {"status": target_status, "version": after_version,
                "actor": actor_user_id, "incident_id": incident_id})
        details: dict[str, object] = {
            "previous_status": row.status, "target_status": target_status, "simulated": True,
        }
        if note is not None:
            details["note"] = note
        append_audit(
            connection, actor_user_id=actor_user_id, actor_role=actor_role,
            action="incident.transitioned", resource_type="incident", resource_id=incident_id,
            request_id=request_id, before_version=row.version, after_version=after_version,
            details=details,
        )
        append_outbox(
            connection, event_type="incident.updated", resource_type="incident",
            resource_id=incident_id, resource_version=after_version,
            payload={"incident_id": incident_id, "status": target_status,
                     "version": after_version, "simulated": True},
        )
        return _updated_incident(connection, incident_id)


def add_incident_note(
    engine: Engine, *, incident_id: str, expected_version: int, note: str,
    actor_user_id: str, actor_role: str, request_id: str,
) -> IncidentNoteResult:
    if actor_role not in {"operator", "engineer", "admin"}:
        raise OperationError(403, "forbidden", "Role cannot add incident notes")
    with engine.begin() as connection:
        row = _locked_incident(connection, incident_id)
        _check_version(row, expected_version)
        after_version = row.version + 1
        _copy_incident_snapshot(
            connection, incident_id=incident_id,
            from_version=row.version, to_version=after_version,
        )
        connection.execute(text("""/* stage5:update-incident-note */
            UPDATE incidents SET version=:version,latest_analysis_id=NULL,updated_at=now()
            WHERE id=:incident_id
        """), {"version": after_version, "incident_id": incident_id})
        audit_id = append_audit(
            connection, actor_user_id=actor_user_id, actor_role=actor_role,
            action="incident.note_added", resource_type="incident", resource_id=incident_id,
            request_id=request_id, before_version=row.version, after_version=after_version,
            details={"note": note, "simulated": True},
        )
        append_outbox(
            connection, event_type="incident.updated", resource_type="incident",
            resource_id=incident_id, resource_version=after_version,
            payload={"incident_id": incident_id, "version": after_version,
                     "change": "note_added", "simulated": True},
        )
        return IncidentNoteResult(incident=_updated_incident(connection, incident_id), audit_id=audit_id)


def _maintenance(row: object) -> MaintenanceEvent:
    return MaintenanceEvent(
        maintenance_id=row.id, run_id=row.run_id, incident_id=row.incident_id,
        station_id=row.station_id, incident_version=row.incident_version,
        action_code=row.action_code, notes=row.notes, outcome_code=row.outcome_code,
        recorded_by=UserReference(
            id=row.recorded_by, username=row.recorded_by_username, role=row.recorded_by_role,
        ),
        recorded_at=row.recorded_at, audit_id=row.audit_id,
    )


MAINTENANCE_COLUMNS = """
    m.id,m.run_id,m.incident_id,m.station_id,m.incident_version,m.action_code,m.notes,m.outcome_code,
    m.recorded_by,u.username AS recorded_by_username,m.recorded_by_role,m.recorded_at,m.audit_id
"""


def create_maintenance(
    engine: Engine, *, incident_id: str, expected_version: int, station_id: str,
    action_code: SafeActionCode, notes: str | None, outcome_code: str | None,
    actor_user_id: str, actor_role: str, request_id: str,
) -> MaintenanceEvent:
    if actor_role not in {"engineer", "admin"}:
        raise OperationError(403, "forbidden", "Engineer or administrator role required")
    if station_id not in ACTION_STATIONS[action_code]:
        raise OperationError(422, "action_not_allowed", "Action is not allowed for this simulated station")
    with engine.begin() as connection:
        row = _locked_incident(connection, incident_id)
        _check_version(row, expected_version)
        station_exists = connection.execute(text("""/* stage5:maintenance-station */
            SELECT 1 FROM stations WHERE id=:station_id AND factory_id='SIM-FAB-01'
        """), {"station_id": station_id}).scalar_one_or_none()
        if station_exists is None:
            raise OperationError(404, "not_found", "Station not found")
        after_version = row.version + 1
        _copy_incident_snapshot(
            connection, incident_id=incident_id,
            from_version=row.version, to_version=after_version,
        )
        maintenance_id = f"mnt_{uuid.uuid4().hex}"
        audit_id = append_audit(
            connection, actor_user_id=actor_user_id, actor_role=actor_role,
            action="maintenance.recorded", resource_type="maintenance_event",
            resource_id=maintenance_id, request_id=request_id,
            before_version=row.version, after_version=after_version,
            details={"station_id": station_id, "action_code": action_code.value,
                     "outcome_recorded": outcome_code is not None, "simulated": True},
        )
        connection.execute(text("""/* stage5:insert-maintenance */
            INSERT INTO maintenance_events
              (id,run_id,incident_id,incident_version,station_id,action_code,notes,outcome_code,
               recorded_by,recorded_by_role,audit_id)
            VALUES (:id,:run_id,:incident_id,:incident_version,:station_id,:action_code,:notes,
                    :outcome_code,:recorded_by,:recorded_by_role,:audit_id)
        """), {"id": maintenance_id, "run_id": row.run_id, "incident_id": incident_id,
                "incident_version": after_version, "station_id": station_id,
                "action_code": action_code.value, "notes": notes, "outcome_code": outcome_code,
                "recorded_by": actor_user_id, "recorded_by_role": actor_role, "audit_id": audit_id})
        connection.execute(text("""/* stage5:update-incident-maintenance */
            UPDATE incidents SET version=:version,latest_analysis_id=NULL,updated_at=now()
            WHERE id=:incident_id
        """), {"version": after_version, "incident_id": incident_id})
        append_outbox(
            connection, event_type="maintenance.recorded", resource_type="maintenance_event",
            resource_id=maintenance_id, resource_version=after_version,
            payload={"maintenance_id": maintenance_id, "incident_id": incident_id,
                     "station_id": station_id, "action_code": action_code.value,
                     "incident_version": after_version, "simulated": True},
        )
        saved = connection.execute(text(f"""/* stage5:get-created-maintenance */
            SELECT {MAINTENANCE_COLUMNS} FROM maintenance_events m
            JOIN users u ON u.id=m.recorded_by WHERE m.id=:id
        """), {"id": maintenance_id}).one()
        return _maintenance(saved)


def list_maintenance(
    engine: Engine, *, run_id: str | None, incident_id: str | None,
    station_id: str | None, cursor: str | None, limit: int,
) -> MaintenancePage:
    conditions: list[str] = []
    params: dict[str, object] = {"limit": limit + 1}
    for name, value in (("run_id", run_id), ("incident_id", incident_id), ("station_id", station_id)):
        if value is not None:
            conditions.append(f"m.{name}=:{name}")
            params[name] = value
    if cursor is not None:
        conditions.append("(m.recorded_at,m.id)<(SELECT recorded_at,id FROM maintenance_events WHERE id=:cursor)")
        params["cursor"] = cursor
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    with engine.connect() as connection:
        rows = connection.execute(text(f"""/* stage5:list-maintenance */
            SELECT {MAINTENANCE_COLUMNS} FROM maintenance_events m
            JOIN users u ON u.id=m.recorded_by
        """ + where + " ORDER BY m.recorded_at DESC,m.id DESC LIMIT :limit"), params).all()
    return MaintenancePage(
        items=[_maintenance(row) for row in rows[:limit]],
        next_cursor=rows[limit - 1].id if len(rows) > limit else None,
    )


def get_maintenance(engine: Engine, maintenance_id: str) -> MaintenanceEvent | None:
    with engine.connect() as connection:
        row = connection.execute(text(f"""/* stage5:get-maintenance */
            SELECT {MAINTENANCE_COLUMNS} FROM maintenance_events m
            JOIN users u ON u.id=m.recorded_by WHERE m.id=:id
        """), {"id": maintenance_id}).first()
    return _maintenance(row) if row is not None else None
