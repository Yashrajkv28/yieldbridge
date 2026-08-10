from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import inspect
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from yieldbridge_api import analytics_runtime
from yieldbridge_api.analytics import EvidenceType, Hypothesis
from yieldbridge_api.analytics_runtime import (
    OperationalSnapshot,
    ProcessFact,
    ResultFact,
    TelemetryFact,
    analyze_operational_snapshot,
    compute_operational_correlation,
    load_operational_snapshot,
    persist_operational_analysis,
    persist_operational_correlation,
)
from yieldbridge_api.api.routes.analytics import IncidentSummary, KpiOverview, router
from yieldbridge_api.auth import AuthorizationContext


START = datetime(2026, 8, 6, tzinfo=UTC)


def _result_measurements(index: int, *, leakage: float, contact: float, temperature: float) -> tuple[tuple[str, float], ...]:
    return tuple(sorted({
        "breakdown_voltage_v": 650.0 - leakage * 0.05,
        "forward_voltage_v": 1.1,
        "leakage_current_ua": leakage,
        "on_resistance_mohm": 40.0 + max(0.0, contact - 35.0) * 0.8,
        "test_duration_ms": 760.0 + index % 3,
        "thermal_resistance_c_per_w": 0.68 + abs(temperature - 25.0) * 0.05,
    }.items()))


def _pattern_snapshot(kind: str, count: int = 128) -> OperationalSnapshot:
    telemetry: list[TelemetryFact] = []
    results: list[ResultFact] = []
    process: list[ProcessFact] = []
    for index in range(count):
        timestamp = START + timedelta(seconds=index)
        site = index % 4 + 1
        lot = f"LOT-{index // 64 + 1}"
        device = f"DEV-{index:04d}"
        alignment = 3.0
        contact = 35.0
        temperature = 25.0
        failed = False
        if kind == "a" and index >= 20:
            alignment = 8.0 + (index - 20) * 0.20
            failed = index >= 56
        elif kind == "b" and site == 3:
            site_exposure = index // 4
            if site_exposure >= 20:
                contact = 50.0 + (site_exposure - 20) * 4.0
                failed = True
        elif kind == "c" and index >= 40:
            temperature = 11.0 if index % 2 else 39.0
            failed = index >= 48
        leakage = 5.0 + alignment * 1.5 + max(0.0, contact - 35.0) * 0.2 + abs(temperature - 25.0)
        for station, name, value, unit in (
            ("PKG-01", "alignment_error_um", alignment, "um"),
            ("PKG-01", "die_visual_score", max(0.0, 100.0 - alignment), "score_0_100"),
            ("PKG-02", "pull_strength_estimate_n", 0.62 + (index % 2) * 0.01, "N"),
            ("TST-01", "socket_contact_resistance_mohm", contact, "mohm"),
            ("TST-01", "chamber_temperature_c", temperature, "degC"),
        ):
            telemetry.append(TelemetryFact(
                event_id=f"evt_{station}_{name}_{index}", device_id=device, lot_id=lot,
                site_id=site if station == "TST-01" else None, station_id=station,
                measurement_name=name, value=value, unit=unit, timestamp=timestamp,
            ))
        result_time = timestamp + timedelta(milliseconds=500)
        results.append(ResultFact(
            event_id=f"evt_result_{index}", device_id=device, lot_id=lot, site_id=site,
            timestamp=result_time, result="fail" if failed else "pass",
            failure_codes=("LEAKAGE_HIGH",) if failed else (),
            measurements=_result_measurements(
                index, leakage=leakage, contact=contact, temperature=temperature
            ),
        ))
        process.extend((
            ProcessFact(f"evt_enter_{index}", device, "TST-02", "enter", timestamp),
            ProcessFact(f"evt_exit_{index}", device, "TST-02", "exit", result_time),
        ))
    return OperationalSnapshot(
        run_id=f"run_{kind}", expected_device_count=count,
        telemetry=tuple(telemetry), results=tuple(results), process_events=tuple(process),
        accepted_event_count=len(telemetry) + len(results) + len(process),
        sequence_continuity=1.0, run_started_at=START,
        run_completed_at=START + timedelta(seconds=count),
    )


def test_pure_no_run_facts_have_null_kpis_and_no_fabricated_incident() -> None:
    analysis = analyze_operational_snapshot(OperationalSnapshot("run_empty", 0))
    assert analysis.signals == ()
    assert analysis.incidents == ()
    assert all(item.data_status == "insufficient_data" for item in analysis.correlations)
    yield_kpi = next(item.value for item in analysis.kpis if item.value.metric == "overall_yield")
    assert yield_kpi.value is None
    assert yield_kpi.data_status == "insufficient_data"


def test_insufficient_incident_emits_sentinel_with_owned_data_quality_evidence() -> None:
    telemetry = tuple(
        TelemetryFact(
            f"evt_sparse_{index}", f"D{index}", "LOT-1", None, "PKG-01",
            "alignment_error_um", 3.0 if index < 20 else 12.0, "um",
            START + timedelta(seconds=index),
        )
        for index in range(31)
    )
    analysis = analyze_operational_snapshot(OperationalSnapshot(
        "run_sparse", 31, telemetry=telemetry, accepted_event_count=31,
    ))
    assert len(analysis.incidents) == 1
    incident = analysis.incidents[0]
    assert len(incident.evidence) == 1
    assert incident.evidence[0].evidence_type is EvidenceType.DATA_QUALITY
    assert incident.evidence[0].metric_key == "insufficient_evidence.data_quality"
    assert len(incident.candidates) == 1
    assert incident.candidates[0].hypothesis is Hypothesis.INSUFFICIENT_EVIDENCE
    assert incident.candidates[0].evidence_ids == (incident.evidence[0].evidence_id,)


def test_normal_operational_control_has_no_positive_signal_or_incident() -> None:
    analysis = analyze_operational_snapshot(_pattern_snapshot("normal"))
    assert analysis.signals == ()
    assert analysis.incidents == ()
    assert next(item.value for item in analysis.kpis if item.value.metric == "overall_yield").value == 1.0


def test_representative_operational_patterns_exercise_all_six_detector_families() -> None:
    signal_types = {
        signal.signal_type
        for kind in ("a", "b", "c")
        for signal in analyze_operational_snapshot(_pattern_snapshot(kind)).signals
    }
    assert {
        "alignment_mean_change", "alignment_ewma_high",
        "contact_resistance_mean_change", "thermal_rolling_sd_high",
        "site_yield_gap", "failure_count_trigger",
    }.issubset(signal_types)


@pytest.mark.parametrize(
    ("kind", "expected"),
    (
        ("a", Hypothesis.PKG_ALIGNMENT_DRIFT),
        ("b", Hypothesis.HANDLER_CONTACT_DEGRADATION),
        ("c", Hypothesis.HANDLER_THERMAL_INSTABILITY),
    ),
)
def test_operational_patterns_lead_expected_public_hypothesis_without_truth_input(
    kind: str, expected: Hypothesis
) -> None:
    snapshot = _pattern_snapshot(kind)
    analysis = analyze_operational_snapshot(snapshot)
    assert analysis.incidents
    ranked = max(analysis.incidents, key=lambda item: len(item.group.signal_ids)).candidates
    assert ranked[0].hypothesis is expected, [
        (item.hypothesis, item.score, item.components) for item in ranked
    ]
    assert len(ranked) == 5
    assert [item.score for item in ranked] == sorted((item.score for item in ranked), reverse=True)


def test_every_concrete_candidate_owns_exactly_five_immutable_evidence_types() -> None:
    incident = analyze_operational_snapshot(_pattern_snapshot("a")).incidents[0]
    evidence = {item.evidence_id: item for item in incident.evidence}
    assert len(incident.candidates) == 5
    for candidate in incident.candidates:
        owned = [evidence[item] for item in candidate.evidence_ids]
        assert {item.evidence_type for item in owned} == set(EvidenceType)
        assert {(item.incident_id, item.incident_version) for item in owned} == {
            (incident.group.incident_id, incident.group.version)
        }
        assert all(len(item.query_hash) == 64 for item in owned)


def test_active_incident_kpi_uses_public_workflow_status_not_assumed_open() -> None:
    snapshot = _pattern_snapshot("a")
    initial = analyze_operational_snapshot(snapshot)
    statuses = {item.group.incident_id: "closed" for item in initial.incidents}
    recomputed = analyze_operational_snapshot(
        snapshot,
        existing_incidents=tuple(item.group for item in initial.incidents),
        incident_statuses=statuses,
    )
    active = next(item.value for item in recomputed.kpis if item.value.metric == "active_incidents")
    assert active.value == 0.0


def test_overview_has_one_unambiguous_line_wide_utilization_snapshot() -> None:
    analysis = analyze_operational_snapshot(_pattern_snapshot("normal"))
    line_values = [
        item.value
        for item in analysis.kpis
        if item.value.metric == "station_utilization" and item.group_dimension == "all"
    ]
    assert len(line_values) == 1
    assert line_values[0].denominator == 4 * 127.5
    assert line_values[0].numerator == 64.0


def test_first_positive_signal_identity_is_stable_as_run_receives_more_facts() -> None:
    partial = analyze_operational_snapshot(_pattern_snapshot("a", count=96))
    complete = analyze_operational_snapshot(
        _pattern_snapshot("a", count=128),
        existing_incidents=tuple(item.group for item in partial.incidents),
    )
    assert {item.signal_id for item in partial.signals} == {item.signal_id for item in complete.signals}
    assert [(item.group.incident_id, item.group.version) for item in complete.incidents] == [
        (item.group.incident_id, item.group.version) for item in partial.incidents
    ]


class _Result:
    def __init__(self, *, first=None, rows=(), scalar=None):
        self._first = first
        self._rows = list(rows)
        self._scalar = scalar

    def first(self):
        return self._first

    def all(self):
        return self._rows

    def scalar_one_or_none(self):
        return self._scalar


class _Row(dict):
    @property
    def _mapping(self):
        return self

    def __getattr__(self, name: str):
        return self[name]


class _RecordingConnection:
    def __init__(self, responses=None):
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.responses = responses or {}

    def execute(self, statement, params=None):
        sql = str(statement)
        self.calls.append((sql, dict(params or {})))
        for marker, result in self.responses.items():
            if marker in sql:
                return result
        return _Result()


class _RecordingEngine:
    def __init__(self, connection: _RecordingConnection):
        self.connection_value = connection

    @contextmanager
    def connect(self):
        yield self.connection_value

    @contextmanager
    def begin(self):
        yield self.connection_value


def test_loader_uses_only_public_accepted_operational_sql() -> None:
    connection = _RecordingConnection({
        "analytics:load-run": _Result(first=_Row(
            id="run_public", devices_per_lot=10, lot_count=1,
            started_at=START, completed_at=None, created_at=START,
        )),
    })
    snapshot = load_operational_snapshot(_RecordingEngine(connection), "run_public")  # type: ignore[arg-type]
    assert snapshot is not None
    sql = "\n".join(statement.lower() for statement, _ in connection.calls)
    assert "accepted_events" in sql
    assert "private." not in sql
    assert "ground_truth" not in sql
    assert "blinding_secret" not in sql
    assert "scenario" not in sql


def test_persistence_is_deterministic_idempotent_and_uses_conflict_guards() -> None:
    analysis = analyze_operational_snapshot(_pattern_snapshot("c"))
    version = analysis.incidents[0].group.version
    connection = _RecordingConnection({
        "analytics:lock-current-incident": _Result(first=_Row(version=version)),
        "analytics:current-incident-snapshot": _Result(first=_Row(
            has_candidates=False, has_evidence=False,
            candidate_set_complete=False,
            all_candidate_evidence_owned_uniquely=True,
        )),
    })
    engine = _RecordingEngine(connection)
    persist_operational_analysis(engine, analysis)  # type: ignore[arg-type]
    midpoint = len(connection.calls)
    persist_operational_analysis(engine, analysis)  # type: ignore[arg-type]
    assert connection.calls[:midpoint] == connection.calls[midpoint:]
    inserts = [sql.lower() for sql, _ in connection.calls[:midpoint] if "insert into" in sql.lower()]
    assert inserts
    assert all("on conflict" in sql for sql in inserts)
    assert not any("private." in sql or "ground_truth" in sql for sql in inserts)
    incident_upsert = next(sql.lower() for sql, _ in connection.calls[:midpoint]
                           if "analytics:persist-incident */" in sql)
    assert "incidents.version < excluded.version" in incident_upsert
    candidate_source_roles = {
        params["source_role"] for sql, params in connection.calls[:midpoint]
        if "analytics:persist-evidence-source */" in sql
    }
    assert candidate_source_roles == {
        "input_measurement", "outcome_measurement", "outcome_result"
    }


def test_complete_current_snapshot_skips_entire_recomputed_incident_owned_set() -> None:
    analysis = analyze_operational_snapshot(_pattern_snapshot("a"))
    version = analysis.incidents[0].group.version
    connection = _RecordingConnection({
        "analytics:lock-current-incident": _Result(first=_Row(version=version)),
        "analytics:current-incident-snapshot": _Result(first=_Row(
            has_candidates=True, has_evidence=True,
            candidate_set_complete=True,
            all_candidate_evidence_owned_uniquely=True,
        )),
    })

    persist_operational_analysis(_RecordingEngine(connection), analysis)  # type: ignore[arg-type]

    sql = "\n".join(statement for statement, _ in connection.calls)
    assert "analytics:persist-signal */" in sql
    assert "analytics:persist-kpi */" in sql
    assert "analytics:persist-incident-signal */" not in sql
    assert "analytics:persist-evidence */" not in sql
    assert "analytics:persist-incident-evidence */" not in sql
    assert "analytics:persist-candidate */" not in sql


def test_stale_recomputation_cannot_write_into_concurrently_advanced_version() -> None:
    analysis = analyze_operational_snapshot(_pattern_snapshot("b"))
    computed_version = analysis.incidents[0].group.version
    connection = _RecordingConnection({
        "analytics:lock-current-incident": _Result(first=_Row(version=computed_version + 1)),
    })

    persist_operational_analysis(_RecordingEngine(connection), analysis)  # type: ignore[arg-type]

    sql = "\n".join(statement for statement, _ in connection.calls)
    assert "analytics:current-incident-snapshot */" not in sql
    assert "analytics:persist-incident-signal */" not in sql
    assert "analytics:persist-evidence */" not in sql
    assert "analytics:persist-candidate */" not in sql


def test_partial_candidate_snapshot_is_not_accepted_as_authoritative() -> None:
    analysis = analyze_operational_snapshot(_pattern_snapshot("a"))
    version = analysis.incidents[0].group.version
    connection = _RecordingConnection({
        "analytics:lock-current-incident": _Result(first=_Row(version=version)),
        "analytics:current-incident-snapshot": _Result(first=_Row(
            has_candidates=True, has_evidence=True,
            candidate_set_complete=False,
            all_candidate_evidence_owned_uniquely=True,
        )),
    })

    persist_operational_analysis(_RecordingEngine(connection), analysis)  # type: ignore[arg-type]

    sql = "\n".join(statement for statement, _ in connection.calls)
    assert "analytics:persist-incident-signal */" in sql
    assert "analytics:persist-evidence */" in sql
    assert "analytics:persist-candidate */" in sql


def test_measurement_correlation_sources_use_measurement_outcome_role() -> None:
    correlation = compute_operational_correlation(
        _pattern_snapshot("a"),
        station_id="PKG-01",
        measurement_name="alignment_error_um",
        outcome_metric="leakage_current_ua",
    )
    connection = _RecordingConnection()
    persist_operational_correlation(
        _RecordingEngine(connection), correlation  # type: ignore[arg-type]
    )
    roles = {
        params["source_role"]
        for sql, params in connection.calls
        if "analytics:persist-correlation-source */" in sql
    }
    assert roles == {"input_measurement", "outcome_measurement"}


def test_correlation_excludes_measurement_after_its_device_result_and_has_p_value() -> None:
    telemetry = tuple(
        TelemetryFact(
            f"evt_input_{index}", f"D{index}", "LOT-1", 1, "PKG-01",
            "alignment_error_um", float(index), "um", START + timedelta(seconds=index),
        )
        for index in (1, 2, 3)
    ) + (
        TelemetryFact(
            "evt_late", "D3", "LOT-1", 1, "PKG-01", "alignment_error_um",
            999.0, "um", START + timedelta(seconds=30),
        ),
    )
    results = tuple(
        ResultFact(
            f"evt_result_{index}", f"D{index}", "LOT-1", 1,
            START + timedelta(seconds=10 + index), "pass", (),
            (("leakage_current_ua", float(index * 2)),),
        )
        for index in (1, 2, 3)
    )
    correlation = compute_operational_correlation(
        OperationalSnapshot(
            "run_order", 3, telemetry=telemetry, results=results,
            accepted_event_count=7, run_started_at=START,
            run_completed_at=START + timedelta(seconds=30),
        ),
        station_id="PKG-01",
        measurement_name="alignment_error_um",
        outcome_metric="leakage_current_ua",
        method="pearson",
    )
    assert [pair.input_event_id for pair in correlation.source_pairs] == [
        "evt_input_1", "evt_input_2", "evt_input_3"
    ]
    assert correlation.coefficient == pytest.approx(1.0)
    assert correlation.p_value == 0.0


def test_public_models_are_closed_exact_millisecond_and_truth_free() -> None:
    overview = KpiOverview(
        run_id="run_public", window_start=START + timedelta(microseconds=123456),
        window_end=START + timedelta(seconds=1), values=[],
    )
    payload = overview.model_dump_json()
    assert ".123Z" in payload
    assert not any(token in payload for token in ("scenario", "ground_truth", "formula_id"))
    with pytest.raises(ValidationError):
        KpiOverview.model_validate({
            "run_id": None, "window_start": None, "window_end": None,
            "values": [], "simulated": True, "ground_truth": "forbidden",
        })
    with pytest.raises(ValidationError):
        IncidentSummary.model_validate({"incident_id": "inc_bad", "exact_scenario": "forbidden"})


def test_no_run_kpi_route_returns_exact_closed_empty_shape() -> None:
    connection = _RecordingConnection({"analytics-api:latest-run": _Result(scalar=None)})
    application = FastAPI()
    application.state.public_engine = _RecordingEngine(connection)
    application.state.auth_context_provider = lambda _request: AuthorizationContext(
        user_id="usr_00000000000000000000000000000000",
        role="admin",
    )
    application.include_router(router, prefix="/api/v1")
    with TestClient(application) as client:
        response = client.get("/api/v1/kpis/overview")
    assert response.status_code == 200
    assert response.json() == {
        "run_id": None,
        "window_start": None,
        "window_end": None,
        "values": [],
        "simulated": True,
    }


def test_kpi_overview_queries_only_frozen_ungrouped_wire_values() -> None:
    connection = _RecordingConnection({
        "analytics-api:latest-run": _Result(scalar="run_public"),
        "analytics-api:kpi-window": _Result(first=_Row(window_start=START, window_end=START)),
        "analytics-api:kpi-values": _Result(rows=()),
    })
    application = FastAPI()
    application.state.public_engine = _RecordingEngine(connection)
    application.state.auth_context_provider = lambda _request: AuthorizationContext(
        user_id="usr_00000000000000000000000000000000",
        role="admin",
    )
    application.include_router(router, prefix="/api/v1")
    with TestClient(application) as client:
        response = client.get("/api/v1/kpis/overview")
    assert response.status_code == 200
    values_sql = next(
        sql for sql, _ in connection.calls if "analytics-api:kpi-values */" in sql
    )
    assert "group_dimension='all'" in values_sql


def test_pure_entrypoint_and_candidate_builder_expose_no_truth_or_scenario_parameter() -> None:
    parameters = set(inspect.signature(analyze_operational_snapshot).parameters)
    assert parameters == {"snapshot", "existing_incidents", "incident_statuses"}
    source = inspect.getsource(analytics_runtime._candidate_components).lower()
    assert not any(token in source for token in ("scenario", "ground_truth", "true_cause", "formula_id"))
