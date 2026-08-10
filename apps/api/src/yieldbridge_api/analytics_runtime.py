"""Operational-only persistence boundary for deterministic Stage 3 analytics.

The pure :func:`analyze_operational_snapshot` entry point accepts only public,
accepted manufacturing facts.  Loading/persistence are deliberately separate
so evaluation can capture a prediction before a differently privileged caller
reads hidden simulator truth.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
from math import isfinite
from typing import Literal, Mapping, Sequence

from sqlalchemy import text
from sqlalchemy.engine import Engine

from yieldbridge_api.analytics import (
    AnalyticalEvidence,
    AnomalyRecord,
    CandidateEvidenceRef,
    CandidateScore,
    EvidenceType,
    FinalTestResult,
    Hypothesis,
    IncidentGroup,
    KpiValue,
    MeasurementPoint,
    ResultPoint,
    active_incidents,
    detect_alignment_change,
    detect_alignment_ewma,
    detect_contact_resistance_change,
    detect_failure_trigger,
    detect_site_yield_gap,
    detect_thermal_variability,
    electrical_reject_rate,
    first_pass_yield,
    overall_yield,
    pearson,
    population_jaccard,
    regroup_incidents,
    score_candidate,
    site_gap_association,
    site_yield,
    sort_candidates,
    spearman,
    station_utilization,
    throughput,
    two_sided_correlation_p_value,
)
from yieldbridge_api.analytics.candidates import (
    TemporalRelation,
    correlation_association,
    data_quality_component,
    fault_signature_component,
    temporal_component,
)


ANALYTICS_QUERY_VERSION = "analytics-query-v1"
CORRELATION_VERSION = "correlation-v1"
EVIDENCE_METHOD_VERSION = "candidate-evidence-v1"
MAX_LINE_TRANSIT = timedelta(minutes=5)

OUTCOME_UNITS: Mapping[str, str] = {
    "failure_indicator": "ratio",
    "leakage_current_ua": "uA",
    "on_resistance_mohm": "mohm",
    "thermal_resistance_c_per_w": "degC/W",
}

INPUT_UNITS: Mapping[tuple[str, str], str] = {
    ("PKG-01", "alignment_error_um"): "um",
    ("PKG-01", "die_visual_score"): "score_0_100",
    ("PKG-02", "pull_strength_estimate_n"): "N",
    ("TST-01", "socket_contact_resistance_mohm"): "mohm",
    ("TST-01", "chamber_temperature_c"): "degC",
}


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _canonical(value: object) -> str:
    return json.dumps(value, allow_nan=False, ensure_ascii=True, separators=(",", ":"), sort_keys=True)


def _token(prefix: str, value: object, length: int = 24) -> str:
    return prefix + sha256(_canonical(value).encode("utf-8")).hexdigest()[:length].upper()


def _query_hash(value: object) -> str:
    return sha256(_canonical(value).encode("utf-8")).hexdigest()


def incident_evidence_identity(
    *, run_id: str, incident_id: str, incident_version: int,
    hypothesis: str, evidence_type: str, method_version: str,
    source_event_ids: Sequence[str],
) -> tuple[str, str]:
    """Return the canonical immutable identity for incident-owned evidence.

    Workflow snapshot carry-forward uses this same function as deterministic
    analytics, so an unchanged asynchronous recomputation converges on the
    existing target-version row instead of appending a semantic duplicate.
    """

    material = {
        "evidence_type": evidence_type,
        "hypothesis": hypothesis,
        "incident_id": incident_id,
        "incident_version": incident_version,
        "method_version": method_version,
        "run_id": run_id,
        "source_event_ids": tuple(source_event_ids),
    }
    query_hash = _query_hash(material)
    return _token("evi_", {"query_hash": query_hash, "evidence_version": 1}), query_hash


def incident_candidate_identity(
    *, incident_id: str, incident_version: int, hypothesis: str, score_version: str,
) -> str:
    return _token("can_", {
        "hypothesis": hypothesis,
        "incident_id": incident_id,
        "incident_version": incident_version,
        "score_version": score_version,
    })


@dataclass(frozen=True, slots=True)
class TelemetryFact:
    event_id: str
    device_id: str | None
    lot_id: str | None
    site_id: int | None
    station_id: str
    measurement_name: str
    value: float
    unit: str
    timestamp: datetime
    quality: str = "valid"

    def __post_init__(self) -> None:
        if not self.event_id or not self.station_id or not self.measurement_name or not self.unit:
            raise ValueError("telemetry operational identity is required")
        if not isfinite(self.value):
            raise ValueError("telemetry values must be finite")
        if self.timestamp.tzinfo is None or self.timestamp.utcoffset() != timedelta(0):
            raise ValueError("telemetry timestamp must be UTC")
        if self.site_id is not None and self.site_id not in {1, 2, 3, 4}:
            raise ValueError("site_id must be 1..4 or null")


@dataclass(frozen=True, slots=True)
class ResultFact:
    event_id: str
    device_id: str
    lot_id: str
    site_id: int
    timestamp: datetime
    result: Literal["pass", "fail"]
    failure_codes: tuple[str, ...]
    measurements: tuple[tuple[str, float], ...]

    def __post_init__(self) -> None:
        if not self.event_id or not self.device_id or not self.lot_id:
            raise ValueError("result operational identity is required")
        if self.site_id not in {1, 2, 3, 4}:
            raise ValueError("site_id must be 1..4")
        if self.timestamp.tzinfo is None or self.timestamp.utcoffset() != timedelta(0):
            raise ValueError("result timestamp must be UTC")
        if self.result == "pass" and self.failure_codes:
            raise ValueError("passing result cannot contain failure codes")
        if self.result == "fail" and not self.failure_codes:
            raise ValueError("failing result requires failure codes")
        if tuple(sorted(self.measurements)) != self.measurements:
            raise ValueError("result measurements must be key-sorted")
        if len({name for name, _ in self.measurements}) != len(self.measurements):
            raise ValueError("result measurement names must be unique")
        if any(not isfinite(value) for _, value in self.measurements):
            raise ValueError("result measurements must be finite")

    def measurement(self, name: str) -> float | None:
        return dict(self.measurements).get(name)


@dataclass(frozen=True, slots=True)
class ProcessFact:
    event_id: str
    device_id: str
    station_id: str
    transition: Literal["enter", "exit"]
    timestamp: datetime

    def __post_init__(self) -> None:
        if not self.event_id or not self.device_id or not self.station_id:
            raise ValueError("process fact identity is required")
        if self.timestamp.tzinfo is None or self.timestamp.utcoffset() != timedelta(0):
            raise ValueError("process timestamp must be UTC")


@dataclass(frozen=True, slots=True)
class OperationalSnapshot:
    run_id: str
    expected_device_count: int
    telemetry: tuple[TelemetryFact, ...] = ()
    results: tuple[ResultFact, ...] = ()
    process_events: tuple[ProcessFact, ...] = ()
    warning_event_ids: tuple[str, ...] = ()
    accepted_event_count: int = 0
    sequence_continuity: float = 1.0
    run_started_at: datetime | None = None
    run_completed_at: datetime | None = None

    def __post_init__(self) -> None:
        if not self.run_id or self.expected_device_count < 0 or self.accepted_event_count < 0:
            raise ValueError("valid public run metadata is required")
        if not isfinite(self.sequence_continuity) or not 0 <= self.sequence_continuity <= 1:
            raise ValueError("sequence_continuity must be finite in [0,1]")
        for value in (self.run_started_at, self.run_completed_at):
            if value is not None and (value.tzinfo is None or value.utcoffset() != timedelta(0)):
                raise ValueError("run timestamps must be UTC")


@dataclass(frozen=True, slots=True)
class KpiSnapshot:
    value: KpiValue
    group_dimension: str
    group_value: str | None


@dataclass(frozen=True, slots=True)
class CorrelationPair:
    input_event_id: str
    outcome_event_id: str


@dataclass(frozen=True, slots=True)
class OperationalCorrelation:
    correlation_id: str
    run_id: str
    station_id: str
    measurement_name: str
    input_unit: str
    outcome_metric: str
    outcome_unit: str
    method: Literal["pearson", "spearman"]
    coefficient: float | None
    p_value: float | None
    sample_size: int
    window_start: datetime
    window_end: datetime
    lot_ids: tuple[str, ...]
    site_ids: tuple[int, ...]
    query_hash: str
    source_pairs: tuple[CorrelationPair, ...]
    evidence_id: str | None
    evidence_version: int | None
    data_status: Literal["available", "insufficient_data"]
    method_version: str = field(default=CORRELATION_VERSION, init=False)


@dataclass(frozen=True, slots=True)
class IncidentAnalytics:
    group: IncidentGroup
    severity: Literal["info", "warning", "critical"]
    affected_device_ids: tuple[str, ...]
    affected_lot_ids: tuple[str, ...]
    affected_site_ids: tuple[int, ...]
    evidence: tuple[AnalyticalEvidence, ...]
    candidates: tuple[CandidateScore, ...]


@dataclass(frozen=True, slots=True)
class OperationalAnalysis:
    run_id: str
    window_start: datetime | None
    window_end: datetime | None
    kpis: tuple[KpiSnapshot, ...]
    signals: tuple[AnomalyRecord, ...]
    incidents: tuple[IncidentAnalytics, ...]
    correlations: tuple[OperationalCorrelation, ...]


def _event_window(snapshot: OperationalSnapshot) -> tuple[datetime | None, datetime | None]:
    timestamps = [item.timestamp for item in snapshot.telemetry]
    timestamps.extend(item.timestamp for item in snapshot.results)
    timestamps.extend(item.timestamp for item in snapshot.process_events)
    if timestamps:
        return min(timestamps), max(timestamps)
    if snapshot.run_started_at is not None:
        return snapshot.run_started_at, snapshot.run_completed_at or snapshot.run_started_at
    return None, None


def _measurement_points(
    snapshot: OperationalSnapshot,
    station_id: str,
    measurement_name: str,
    *,
    site_id: int | None = None,
) -> tuple[MeasurementPoint, ...]:
    selected = (
        item for item in snapshot.telemetry
        if item.station_id == station_id
        and item.measurement_name == measurement_name
        and (site_id is None or item.site_id == site_id)
    )
    return tuple(
        MeasurementPoint(item.timestamp, item.value if item.quality != "missing" else None, item.event_id)
        for item in sorted(selected, key=lambda item: (item.timestamp, item.event_id))
    )


def _result_points(snapshot: OperationalSnapshot) -> tuple[ResultPoint, ...]:
    return tuple(
        ResultPoint(item.timestamp, item.result == "pass", item.site_id, item.event_id)
        for item in sorted(snapshot.results, key=lambda item: (item.timestamp, item.event_id))
    )


def _signals(snapshot: OperationalSnapshot) -> tuple[AnomalyRecord, ...]:
    alignment = _measurement_points(snapshot, "PKG-01", "alignment_error_um")
    contact = _measurement_points(snapshot, "TST-01", "socket_contact_resistance_mohm", site_id=3)
    thermal = _measurement_points(snapshot, "TST-01", "chamber_temperature_c")
    results = _result_points(snapshot)
    def first_positive(points: Sequence[object], minimum: int, detector: object) -> AnomalyRecord | None:
        for end in range(minimum, len(points) + 1):
            candidate = detector(points[:end])  # type: ignore[operator]
            if candidate is not None:
                return candidate
        return None

    detected: list[AnomalyRecord | None] = [
        first_positive(
            alignment, 31,
            lambda values: detect_alignment_change(values, run_id=snapshot.run_id),
        ),
        detect_alignment_ewma(alignment, run_id=snapshot.run_id, control_limit=6.0),
        first_positive(
            contact, 31,
            lambda values: detect_contact_resistance_change(values, run_id=snapshot.run_id),
        ),
        first_positive(
            thermal, 16,
            lambda values: detect_thermal_variability(values, run_id=snapshot.run_id),
        ),
    ]
    detected.extend(first_positive(
        results, 60,
        lambda values, selected_site=site_id: detect_site_yield_gap(
            values, run_id=snapshot.run_id, candidate_site_id=selected_site
        ),
    ) for site_id in (1, 2, 3, 4))
    detected.append(first_positive(
        results, 8,
        lambda values: detect_failure_trigger(values, run_id=snapshot.run_id),
    ))
    return tuple(sorted((item for item in detected if item is not None), key=lambda item: item.signal_id))


def _merge_duration(intervals: Sequence[tuple[datetime, datetime]]) -> float:
    ordered = sorted((start, end) for start, end in intervals if end >= start)
    merged: list[tuple[datetime, datetime]] = []
    for start, end in ordered:
        if not merged or start > merged[-1][1]:
            merged.append((start, end))
        else:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
    return sum((end - start).total_seconds() for start, end in merged)


def _station_running_seconds(snapshot: OperationalSnapshot, station_id: str) -> float:
    per_device: dict[str, datetime] = {}
    intervals: list[tuple[datetime, datetime]] = []
    for item in sorted(
        (event for event in snapshot.process_events if event.station_id == station_id),
        key=lambda event: (event.timestamp, event.event_id),
    ):
        if item.transition == "enter":
            per_device[item.device_id] = item.timestamp
        elif item.device_id in per_device:
            intervals.append((per_device.pop(item.device_id), item.timestamp))
    return _merge_duration(intervals)


def _kpis(
    snapshot: OperationalSnapshot,
    window_start: datetime | None,
    window_end: datetime | None,
    incident_statuses: Sequence[str],
) -> tuple[KpiSnapshot, ...]:
    results = tuple(
        FinalTestResult(item.device_id, item.site_id, item.result, item.failure_codes)
        for item in snapshot.results
    )
    values: list[KpiSnapshot] = [
        KpiSnapshot(overall_yield(results), "all", None),
        KpiSnapshot(first_pass_yield(results), "all", None),
        KpiSnapshot(electrical_reject_rate(results), "all", None),
        KpiSnapshot(active_incidents(incident_statuses), "all", None),
    ]
    if window_start is None or window_end is None:
        fallback = snapshot.run_started_at or datetime(1970, 1, 1, tzinfo=UTC)
        throughput_value = throughput(len(results), fallback, fallback)
    else:
        throughput_value = throughput(len(results), window_start, window_end)
    values.append(KpiSnapshot(throughput_value, "all", None))
    values.extend(KpiSnapshot(site_yield(results, site), "site", str(site)) for site in (1, 2, 3, 4))
    observed = (window_end - window_start).total_seconds() if window_start and window_end else 0.0
    total_running = 0.0
    for station_id in ("PKG-01", "PKG-02", "TST-01", "TST-02"):
        running = min(observed, _station_running_seconds(snapshot, station_id)) if observed else 0.0
        total_running += running
        values.append(
            KpiSnapshot(station_utilization(running, observed), "station", station_id)
        )
    # The frozen overview wire shape has no grouping fields, so retain a single
    # unambiguous line-wide utilization alongside the per-station snapshots used
    # by grouped/series consumers.
    values.append(
        KpiSnapshot(station_utilization(total_running, observed * 4), "all", None)
    )
    return tuple(values)


def compute_operational_correlation(
    snapshot: OperationalSnapshot,
    *,
    station_id: str,
    measurement_name: str,
    outcome_metric: str,
    method: Literal["pearson", "spearman"] = "spearman",
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    lot_ids: Sequence[str] = (),
    site_ids: Sequence[int] = (),
) -> OperationalCorrelation:
    """Compute one versioned statistic by pairing public facts on device ID."""

    input_unit = INPUT_UNITS.get((station_id, measurement_name))
    outcome_unit = OUTCOME_UNITS.get(outcome_metric)
    if input_unit is None or outcome_unit is None:
        raise ValueError("unregistered operational correlation input/outcome")
    if any(site not in {1, 2, 3, 4} for site in site_ids):
        raise ValueError("site filters must be 1..4")
    available_start, available_end = _event_window(snapshot)
    start = window_start or available_start or snapshot.run_started_at
    end = window_end or available_end or snapshot.run_completed_at
    if start is None or end is None:
        fallback = datetime(1970, 1, 1, tzinfo=UTC)
        start = end = fallback
    start, end = _utc(start), _utc(end)
    if start > end:
        raise ValueError("correlation window is reversed")
    lot_filter = tuple(sorted(set(lot_ids)))
    site_filter = tuple(sorted(set(site_ids)))
    results = {
        item.device_id: item for item in snapshot.results
        if start <= item.timestamp <= end
        and (not lot_filter or item.lot_id in lot_filter)
        and (not site_filter or item.site_id in site_filter)
    }
    inputs: dict[str, TelemetryFact] = {}
    for item in sorted(snapshot.telemetry, key=lambda value: (value.timestamp, value.event_id)):
        if (
            item.station_id == station_id
            and item.measurement_name == measurement_name
            and item.device_id in results
            and item.timestamp <= results[item.device_id].timestamp
            and item.quality != "missing"
            and start <= item.timestamp <= end
        ):
            inputs[item.device_id or ""] = item
    pairs: list[CorrelationPair] = []
    left: list[float] = []
    right: list[float] = []
    for device_id in sorted(set(inputs).intersection(results)):
        result = results[device_id]
        outcome = 1.0 if result.result == "fail" else 0.0
        if outcome_metric != "failure_indicator":
            measured = result.measurement(outcome_metric)
            if measured is None:
                continue
            outcome = measured
        left.append(inputs[device_id].value)
        right.append(outcome)
        pairs.append(CorrelationPair(inputs[device_id].event_id, result.event_id))
    statistic = pearson(left, right) if method == "pearson" else spearman(left, right)
    query = {
        "filters": {"lot_ids": lot_filter, "site_ids": site_filter},
        "measurement_name": measurement_name,
        "method": method,
        "outcome_metric": outcome_metric,
        "query_version": ANALYTICS_QUERY_VERSION,
        "run_id": snapshot.run_id,
        "station_id": station_id,
        "window_end": end.isoformat(),
        "window_start": start.isoformat(),
    }
    query_hash = _query_hash(query)
    correlation_id = _token("cor_", {"method_version": CORRELATION_VERSION, "query_hash": query_hash})
    evidence_id = (
        _token("evi_", {"kind": "correlation", "query_hash": query_hash, "version": CORRELATION_VERSION})
        if statistic.data_status == "available" else None
    )
    return OperationalCorrelation(
        correlation_id=correlation_id,
        run_id=snapshot.run_id,
        station_id=station_id,
        measurement_name=measurement_name,
        input_unit=input_unit,
        outcome_metric=outcome_metric,
        outcome_unit=outcome_unit,
        method=method,
        coefficient=statistic.coefficient,
        p_value=two_sided_correlation_p_value(statistic.coefficient, statistic.sample_size),
        sample_size=statistic.sample_size,
        window_start=start,
        window_end=end,
        lot_ids=lot_filter,
        site_ids=site_filter,
        query_hash=query_hash,
        source_pairs=tuple(pairs),
        evidence_id=evidence_id,
        evidence_version=1 if evidence_id else None,
        data_status=statistic.data_status,
    )


def _default_correlations(snapshot: OperationalSnapshot) -> tuple[OperationalCorrelation, ...]:
    definitions = (
        ("PKG-01", "alignment_error_um", "leakage_current_ua", ()),
        ("PKG-01", "die_visual_score", "failure_indicator", ()),
        ("PKG-02", "pull_strength_estimate_n", "failure_indicator", ()),
        ("TST-01", "socket_contact_resistance_mohm", "on_resistance_mohm", (3,)),
        ("TST-01", "chamber_temperature_c", "thermal_resistance_c_per_w", ()),
    )
    return tuple(
        compute_operational_correlation(
            snapshot,
            station_id=station,
            measurement_name=measurement,
            outcome_metric=outcome,
            method="spearman",
            site_ids=sites,
        )
        for station, measurement, outcome, sites in definitions
    )


def _correlation_for(
    correlations: Sequence[OperationalCorrelation], station: str, measurement: str, outcome: str
) -> OperationalCorrelation | None:
    return next(
        (
            item for item in correlations
            if item.station_id == station
            and item.measurement_name == measurement
            and item.outcome_metric == outcome
        ),
        None,
    )


def _relation(cause_signals: Sequence[AnomalyRecord], outcomes: Sequence[ResultFact]) -> float:
    if not cause_signals or not outcomes:
        return temporal_component(TemporalRelation.INDETERMINATE) or 0.3
    cause_start = min(item.window_start for item in cause_signals)
    cause_end = min(item.window_end for item in cause_signals)
    contemporaneous = tuple(item for item in outcomes if item.timestamp >= cause_start)
    outcome_start = min(item.timestamp for item in contemporaneous or outcomes)
    if cause_end <= outcome_start and outcome_start - cause_end <= MAX_LINE_TRANSIT:
        relation = TemporalRelation.PRECEDES_WITHIN_MAX_LAG
    elif cause_start <= outcome_start <= max(item.window_end for item in cause_signals) + MAX_LINE_TRANSIT:
        relation = TemporalRelation.OVERLAPPING_PLAUSIBLE
    else:
        relation = TemporalRelation.AFTER if cause_start > outcome_start else TemporalRelation.INDETERMINATE
    return temporal_component(relation) or 0.0


def _scope_tokens(signals: Sequence[AnomalyRecord], outcomes: Sequence[ResultFact]) -> frozenset[str]:
    tokens: set[str] = set()
    sites = {item.site_id for item in outcomes}
    lots = {item.lot_id for item in outcomes}
    if sites == {3}:
        tokens.add("site_scope:3")
    if len(sites) > 1:
        tokens.add("site_scope:multiple")
    if len(lots) == 1:
        tokens.add("lot_scope:single")
    if len(lots) > 1:
        tokens.add("lot_scope:multiple")
    types = {item.signal_type for item in signals}
    if types.intersection({"alignment_mean_change", "alignment_ewma_high"}):
        tokens.add("signal:alignment")
    if "contact_resistance_mean_change" in types:
        tokens.add("signal:contact")
    if "thermal_rolling_sd_high" in types:
        tokens.add("signal:thermal")
    return frozenset(tokens)


EXPECTED_POPULATIONS: Mapping[Hypothesis, frozenset[str]] = {
    Hypothesis.PKG_ALIGNMENT_DRIFT: frozenset(
        {"site_scope:multiple", "lot_scope:multiple", "signal:alignment"}
    ),
    Hypothesis.HANDLER_CONTACT_DEGRADATION: frozenset(
        {"site_scope:3", "lot_scope:multiple", "signal:contact"}
    ),
    Hypothesis.HANDLER_THERMAL_INSTABILITY: frozenset(
        {"site_scope:multiple", "lot_scope:multiple", "signal:thermal"}
    ),
    Hypothesis.TESTER_CALIBRATION_OFFSET: frozenset(
        {"site_scope:multiple", "lot_scope:multiple", "signal:tester_shift"}
    ),
    Hypothesis.UPSTREAM_LOT_QUALITY: frozenset(
        {"site_scope:multiple", "lot_scope:single", "signal:upstream_lot"}
    ),
}


def _yield_gaps(results: Sequence[ResultFact], dimension: Literal["site", "lot"]) -> dict[str, float]:
    groups: dict[str, list[ResultFact]] = {}
    for item in results:
        key = str(item.site_id) if dimension == "site" else item.lot_id
        groups.setdefault(key, []).append(item)
    overall = sum(item.result == "pass" for item in results) / len(results) if results else 0.0
    return {
        key: abs(sum(item.result == "pass" for item in items) / len(items) - overall)
        for key, items in groups.items()
    }


def _candidate_components(
    hypothesis: Hypothesis,
    *,
    signals: Sequence[AnomalyRecord],
    outcomes: Sequence[ResultFact],
    correlations: Sequence[OperationalCorrelation],
    data_quality: float,
) -> tuple[float, float, float, float, float]:
    signal_types = {item.signal_type for item in signals}
    failed_outcomes = tuple(item for item in outcomes if item.result == "fail") or tuple(outcomes)
    observed_scope = _scope_tokens(signals, failed_outcomes)
    population = population_jaccard(observed_scope, EXPECTED_POPULATIONS[hypothesis]) or 0.0
    site_gaps = _yield_gaps(outcomes, "site")
    lot_gaps = _yield_gaps(outcomes, "lot")
    maximum_site_gap = max(site_gaps.values(), default=0.0)
    maximum_lot_gap = max(lot_gaps.values(), default=0.0)
    site3_count = sum(item.site_id == 3 for item in outcomes)
    other_count = len(outcomes) - site3_count
    site3_signal = next((item for item in signals if item.signal_type == "site_yield_gap" and
                         item.source_query.filters == (("candidate_site_id", "3"),)), None)

    if hypothesis is Hypothesis.PKG_ALIGNMENT_DRIFT:
        direct = [item for item in signals if item.signal_type in {"alignment_mean_change", "alignment_ewma_high"}]
        correlation = _correlation_for(correlations, "PKG-01", "alignment_error_um", "leakage_current_ua")
        association = correlation_association(
            correlation.coefficient if correlation else None, correlation.sample_size if correlation else 0
        ) or 0.0
        signature = fault_signature_component(
            ["alignment_mean_change" in signal_types, "alignment_ewma_high" in signal_types, association]
        ) or 0.0
        temporal = _relation(direct, failed_outcomes)
    elif hypothesis is Hypothesis.HANDLER_CONTACT_DEGRADATION:
        direct = [item for item in signals if item.signal_type == "contact_resistance_mean_change"]
        correlation = _correlation_for(
            correlations, "TST-01", "socket_contact_resistance_mohm", "on_resistance_mohm"
        )
        correlation_value = correlation_association(
            correlation.coefficient if correlation else None, correlation.sample_size if correlation else 0
        ) or 0.0
        gap_value = site_gap_association(
            site3_signal.observed_value if site3_signal else None, site3_count, other_count
        ) or 0.0
        association = max(correlation_value, gap_value)
        other_site_stability = max(0.0, 1.0 - maximum_site_gap) if site3_signal else 0.0
        signature = fault_signature_component(
            ["contact_resistance_mean_change" in signal_types, site3_signal is not None, other_site_stability]
        ) or 0.0
        temporal = _relation(direct, failed_outcomes)
    elif hypothesis is Hypothesis.HANDLER_THERMAL_INSTABILITY:
        direct = [item for item in signals if item.signal_type == "thermal_rolling_sd_high"]
        correlation = _correlation_for(
            correlations, "TST-01", "chamber_temperature_c", "thermal_resistance_c_per_w"
        )
        association = correlation_association(
            correlation.coefficient if correlation else None, correlation.sample_size if correlation else 0
        ) or 0.0
        multi_site = len({item.site_id for item in failed_outcomes}) > 1
        signature = fault_signature_component(
            ["thermal_rolling_sd_high" in signal_types, association, multi_site]
        ) or 0.0
        temporal = _relation(direct, failed_outcomes)
    elif hypothesis is Hypothesis.TESTER_CALIBRATION_OFFSET:
        temporal = temporal_component(TemporalRelation.INDETERMINATE) or 0.3
        # The MVP has no public tester-metadata-change detector.  Uniform
        # failures alone are not evidence of calibration offset, so this
        # explicit control alternative receives no invented association/signature.
        association = 0.0
        signature = fault_signature_component([False]) or 0.0
    else:
        upstream = [item for item in signals if item.station_id in {"PKG-01", "PKG-02"}]
        temporal = _relation(upstream, failed_outcomes)
        association = min(1.0, maximum_lot_gap / 0.25)
        concentrated = bool(failed_outcomes) and len({item.lot_id for item in failed_outcomes}) == 1
        visual = _correlation_for(correlations, "PKG-01", "die_visual_score", "failure_indicator")
        visual_association = correlation_association(
            visual.coefficient if visual else None, visual.sample_size if visual else 0
        ) or 0.0
        signature = fault_signature_component([concentrated, association, visual_association]) or 0.0
    return temporal, population, association, signature, data_quality


def _evidence_for_candidate(
    *,
    run_id: str,
    group: IncidentGroup,
    hypothesis: Hypothesis,
    components: tuple[float, float, float, float, float],
    source_event_ids: tuple[str, ...],
    association_event_ids: tuple[str, ...] = (),
) -> tuple[AnalyticalEvidence, ...]:
    result: list[AnalyticalEvidence] = []
    for evidence_type, value in zip(EvidenceType, components, strict=True):
        evidence_sources = (
            association_event_ids
            if evidence_type is EvidenceType.ASSOCIATION and association_event_ids
            else source_event_ids
        )
        evidence_sample_size = (
            len(evidence_sources) // 2
            if evidence_type is EvidenceType.ASSOCIATION and association_event_ids
            else len(evidence_sources)
        )
        evidence_id, query_hash = incident_evidence_identity(
            run_id=run_id,
            incident_id=group.incident_id,
            incident_version=group.version,
            hypothesis=hypothesis.value,
            evidence_type=evidence_type.value,
            method_version=EVIDENCE_METHOD_VERSION,
            source_event_ids=evidence_sources,
        )
        result.append(
            AnalyticalEvidence(
                evidence_id=evidence_id,
                evidence_version=1,
                run_id=run_id,
                owner_type="incident",
                incident_id=group.incident_id,
                incident_version=group.version,
                evidence_type=evidence_type,
                metric_key=f"{hypothesis.value.lower()}.{evidence_type.value}",
                value=value,
                unit="ratio",
                window_start=group.window_start,
                window_end=group.window_end,
                sample_size=evidence_sample_size,
                method_version=EVIDENCE_METHOD_VERSION,
                query_hash=query_hash,
                source_event_ids=evidence_sources,
            )
        )
    return tuple(result)


def _candidate_primary_correlation(
    hypothesis: Hypothesis,
    correlations: Sequence[OperationalCorrelation],
) -> OperationalCorrelation | None:
    definition: tuple[str, str, str] | None
    if hypothesis is Hypothesis.PKG_ALIGNMENT_DRIFT:
        definition = ("PKG-01", "alignment_error_um", "leakage_current_ua")
    elif hypothesis is Hypothesis.HANDLER_CONTACT_DEGRADATION:
        definition = ("TST-01", "socket_contact_resistance_mohm", "on_resistance_mohm")
    elif hypothesis is Hypothesis.HANDLER_THERMAL_INSTABILITY:
        definition = ("TST-01", "chamber_temperature_c", "thermal_resistance_c_per_w")
    elif hypothesis is Hypothesis.UPSTREAM_LOT_QUALITY:
        definition = ("PKG-01", "die_visual_score", "failure_indicator")
    else:
        definition = None
    if definition is None:
        return None
    correlation = _correlation_for(correlations, *definition)
    if correlation is None or correlation.data_status != "available":
        return None
    return correlation


def _candidate_association_sources(
    hypothesis: Hypothesis,
    correlations: Sequence[OperationalCorrelation],
) -> tuple[str, ...]:
    correlation = _candidate_primary_correlation(hypothesis, correlations)
    if correlation is None:
        return ()
    return tuple(sorted({
        event_id
        for pair in correlation.source_pairs
        for event_id in (pair.input_event_id, pair.outcome_event_id)
    }))


def _incident_analytics(
    snapshot: OperationalSnapshot,
    groups: Sequence[IncidentGroup],
    signals: Sequence[AnomalyRecord],
    correlations: Sequence[OperationalCorrelation],
) -> tuple[IncidentAnalytics, ...]:
    signal_by_id = {item.signal_id: item for item in signals}
    telemetry_by_event = {item.event_id: item for item in snapshot.telemetry}
    result_by_event = {item.event_id: item for item in snapshot.results}
    completeness = (
        min(1.0, len(snapshot.results) / snapshot.expected_device_count)
        if snapshot.expected_device_count else (1.0 if snapshot.results else 0.0)
    )
    integrity = max(
        0.0,
        1.0 - len(set(snapshot.warning_event_ids)) / max(1, snapshot.accepted_event_count),
    )
    quality = data_quality_component(
        completeness=completeness,
        integrity=integrity,
        sample_size=len(snapshot.results),
        sequence_continuity=snapshot.sequence_continuity,
    ) or 0.0
    bundles: list[IncidentAnalytics] = []
    for group in groups:
        group_signals = tuple(signal_by_id[item] for item in group.signal_ids)
        source_ids = tuple(sorted({event for signal in group_signals for event in signal.source_event_ids}))
        source_results = tuple(
            sorted(
                (result_by_event[item] for item in source_ids if item in result_by_event),
                key=lambda item: (item.timestamp, item.event_id),
            )
        )
        if not source_results:
            source_devices = {
                telemetry_by_event[item].device_id for item in source_ids
                if item in telemetry_by_event and telemetry_by_event[item].device_id is not None
            }
            source_results = tuple(
                item for item in snapshot.results
                if item.device_id in source_devices
                or group.window_start <= item.timestamp <= group.window_end + MAX_LINE_TRANSIT
            )
        outcomes = tuple(item for item in source_results if item.result == "fail") or source_results
        affected_devices = tuple(sorted({item.device_id for item in outcomes}))
        affected_lots = tuple(sorted({item.lot_id for item in outcomes}))
        affected_sites = tuple(sorted({item.site_id for item in outcomes}))
        has_failure_trigger = any(item.signal_type == "failure_count_trigger" for item in group_signals)
        severity: Literal["info", "warning", "critical"] = "critical" if has_failure_trigger else "warning"
        evidence: list[AnalyticalEvidence] = []
        candidates: list[CandidateScore] = []
        # At least three accepted outcomes are required for candidate association.
        if len(source_results) < 3:
            insufficient_material = {
                "evidence_type": EvidenceType.DATA_QUALITY.value,
                "hypothesis": Hypothesis.INSUFFICIENT_EVIDENCE.value,
                "incident_id": group.incident_id,
                "incident_version": group.version,
                "method_version": EVIDENCE_METHOD_VERSION,
                "run_id": snapshot.run_id,
                "source_event_ids": source_ids,
            }
            insufficient_hash = _query_hash(insufficient_material)
            insufficient_evidence = AnalyticalEvidence(
                evidence_id=_token(
                    "evi_", {"query_hash": insufficient_hash, "evidence_version": 1}
                ),
                evidence_version=1,
                run_id=snapshot.run_id,
                owner_type="incident",
                incident_id=group.incident_id,
                incident_version=group.version,
                evidence_type=EvidenceType.DATA_QUALITY,
                metric_key="insufficient_evidence.data_quality",
                value=quality,
                unit="ratio",
                window_start=group.window_start,
                window_end=group.window_end,
                sample_size=len(source_results),
                method_version=EVIDENCE_METHOD_VERSION,
                query_hash=insufficient_hash,
                source_event_ids=source_ids,
            )
            evidence.append(insufficient_evidence)
            candidates.append(
                CandidateScore(
                    hypothesis=Hypothesis.INSUFFICIENT_EVIDENCE,
                    score=0.0,
                    confidence_label="insufficient_evidence",
                    components=score_candidate(
                        Hypothesis.PKG_ALIGNMENT_DRIFT,
                        temporal_precedence=None,
                        affected_population_match=None,
                        statistical_association=None,
                        fault_signature_match=None,
                        data_quality_score=None,
                        evidence=(),
                    ).components,
                    evidence_ids=(insufficient_evidence.evidence_id,),
                )
            )
        else:
            for hypothesis in (
                Hypothesis.PKG_ALIGNMENT_DRIFT,
                Hypothesis.HANDLER_CONTACT_DEGRADATION,
                Hypothesis.HANDLER_THERMAL_INSTABILITY,
                Hypothesis.TESTER_CALIBRATION_OFFSET,
                Hypothesis.UPSTREAM_LOT_QUALITY,
            ):
                components = _candidate_components(
                    hypothesis,
                    signals=group_signals,
                    outcomes=source_results,
                    correlations=correlations,
                    data_quality=quality,
                )
                candidate_evidence = _evidence_for_candidate(
                    run_id=snapshot.run_id,
                    group=group,
                    hypothesis=hypothesis,
                    components=components,
                    source_event_ids=source_ids,
                    association_event_ids=_candidate_association_sources(hypothesis, correlations),
                )
                evidence.extend(candidate_evidence)
                candidates.append(
                    score_candidate(
                        hypothesis,
                        temporal_precedence=components[0],
                        affected_population_match=components[1],
                        statistical_association=components[2],
                        fault_signature_match=components[3],
                        data_quality_score=components[4],
                        evidence=tuple(CandidateEvidenceRef(item, hypothesis) for item in candidate_evidence),
                    )
                )
        bundles.append(
            IncidentAnalytics(
                group=group,
                severity=severity,
                affected_device_ids=affected_devices,
                affected_lot_ids=affected_lots,
                affected_site_ids=affected_sites,
                evidence=tuple(evidence),
                candidates=sort_candidates(candidates),
            )
        )
    return tuple(bundles)


def analyze_operational_snapshot(
    snapshot: OperationalSnapshot,
    *,
    existing_incidents: Sequence[IncidentGroup] = (),
    incident_statuses: Mapping[str, str] | None = None,
) -> OperationalAnalysis:
    """Analyze public facts without a database, scenario label, or truth config."""

    window_start, window_end = _event_window(snapshot)
    signals = _signals(snapshot)
    groups = regroup_incidents(
        signals,
        max_transit=MAX_LINE_TRANSIT,
        existing=existing_incidents,
    )
    correlations = _default_correlations(snapshot)
    incidents = _incident_analytics(snapshot, groups, signals, correlations)
    known_statuses = incident_statuses or {}
    statuses = [known_statuses.get(item.group.incident_id, "open") for item in incidents]
    kpis = _kpis(snapshot, window_start, window_end, statuses)
    return OperationalAnalysis(
        run_id=snapshot.run_id,
        window_start=window_start,
        window_end=window_end,
        kpis=kpis,
        signals=signals,
        incidents=incidents,
        correlations=correlations,
    )


def _mapping(row: object) -> Mapping[str, object]:
    return row._mapping if hasattr(row, "_mapping") else row  # type: ignore[return-value]


def load_operational_snapshot(engine: Engine, run_id: str) -> OperationalSnapshot | None:
    """Load only accepted public operational facts through the injected engine."""

    with engine.connect() as connection:
        run_row = connection.execute(
            text("""/* analytics:load-run */
                SELECT id, devices_per_lot, lot_count, started_at, completed_at, created_at
                FROM simulation_runs WHERE id=:run_id
            """),
            {"run_id": run_id},
        ).first()
        if run_row is None:
            return None
        run = _mapping(run_row)
        telemetry_rows = connection.execute(
            text("""/* analytics:load-telemetry */
                SELECT t.source_event_id,t.device_id,t.lot_id,t.site_id,t.station_id,
                       t.measurement_name,t.value,t.unit,t.event_timestamp,t.quality
                FROM telemetry t
                JOIN accepted_events a ON a.event_id=t.source_event_id AND a.run_id=t.run_id
                WHERE t.run_id=:run_id
                ORDER BY t.event_timestamp,t.source_event_id,t.measurement_name
            """),
            {"run_id": run_id},
        ).all()
        result_rows = connection.execute(
            text("""/* analytics:load-results */
                SELECT r.source_event_id,r.device_id,r.lot_id,r.site_id,r.event_timestamp,
                       r.result,r.failure_codes,r.breakdown_voltage_v,r.leakage_current_ua,
                       r.on_resistance_mohm,r.forward_voltage_v,
                       r.thermal_resistance_c_per_w,r.test_duration_ms
                FROM test_results r
                JOIN accepted_events a ON a.event_id=r.source_event_id AND a.run_id=r.run_id
                WHERE r.run_id=:run_id ORDER BY r.event_timestamp,r.source_event_id
            """),
            {"run_id": run_id},
        ).all()
        process_rows = connection.execute(
            text("""/* analytics:load-process */
                SELECT p.source_event_id,p.device_id,p.station_id,p.transition,p.event_timestamp
                FROM process_events p
                JOIN accepted_events a ON a.event_id=p.source_event_id AND a.run_id=p.run_id
                WHERE p.run_id=:run_id ORDER BY p.event_timestamp,p.source_event_id
            """),
            {"run_id": run_id},
        ).all()
        warning_rows = connection.execute(
            text("""/* analytics:load-warnings */
                SELECT w.event_id FROM data_quality_warnings w
                JOIN accepted_events a ON a.event_id=w.event_id AND a.run_id=w.run_id
                WHERE w.run_id=:run_id ORDER BY w.event_id
            """),
            {"run_id": run_id},
        ).all()
        sequence_rows = connection.execute(
            text("""/* analytics:load-sequences */
                SELECT station_id,COUNT(*) AS event_count,
                       COUNT(DISTINCT sequence_number) AS distinct_count,
                       MIN(sequence_number) AS minimum_sequence,
                       MAX(sequence_number) AS maximum_sequence
                FROM accepted_events WHERE run_id=:run_id
                GROUP BY station_id ORDER BY station_id
            """),
            {"run_id": run_id},
        ).all()

    telemetry = tuple(
        TelemetryFact(
            event_id=str(_mapping(row)["source_event_id"]),
            device_id=_mapping(row)["device_id"],  # type: ignore[arg-type]
            lot_id=_mapping(row)["lot_id"],  # type: ignore[arg-type]
            site_id=_mapping(row)["site_id"],  # type: ignore[arg-type]
            station_id=str(_mapping(row)["station_id"]),
            measurement_name=str(_mapping(row)["measurement_name"]),
            value=float(_mapping(row)["value"]),
            unit=str(_mapping(row)["unit"]),
            timestamp=_utc(_mapping(row)["event_timestamp"]),  # type: ignore[arg-type]
            quality=str(_mapping(row)["quality"]),
        )
        for row in telemetry_rows
    )
    measurement_names = (
        "breakdown_voltage_v", "forward_voltage_v", "leakage_current_ua",
        "on_resistance_mohm", "test_duration_ms", "thermal_resistance_c_per_w",
    )
    results = tuple(
        ResultFact(
            event_id=str(_mapping(row)["source_event_id"]),
            device_id=str(_mapping(row)["device_id"]),
            lot_id=str(_mapping(row)["lot_id"]),
            site_id=int(_mapping(row)["site_id"]),
            timestamp=_utc(_mapping(row)["event_timestamp"]),  # type: ignore[arg-type]
            result=str(_mapping(row)["result"]),  # type: ignore[arg-type]
            failure_codes=tuple(_mapping(row)["failure_codes"] or ()),  # type: ignore[arg-type]
            measurements=tuple(sorted(
                (name, float(_mapping(row)[name])) for name in measurement_names
            )),
        )
        for row in result_rows
    )
    process = tuple(
        ProcessFact(
            event_id=str(_mapping(row)["source_event_id"]),
            device_id=str(_mapping(row)["device_id"]),
            station_id=str(_mapping(row)["station_id"]),
            transition=str(_mapping(row)["transition"]),  # type: ignore[arg-type]
            timestamp=_utc(_mapping(row)["event_timestamp"]),  # type: ignore[arg-type]
        )
        for row in process_rows
    )
    event_count = 0
    continuity_weighted = 0.0
    for row in sequence_rows:
        mapped = _mapping(row)
        count = int(mapped["event_count"])
        minimum = int(mapped["minimum_sequence"])
        maximum = int(mapped["maximum_sequence"])
        distinct = int(mapped["distinct_count"])
        event_count += count
        continuity_weighted += count * distinct / max(1, maximum - minimum + 1)
    return OperationalSnapshot(
        run_id=run_id,
        expected_device_count=int(run["devices_per_lot"]) * int(run["lot_count"]),
        telemetry=telemetry,
        results=results,
        process_events=process,
        warning_event_ids=tuple(str(_mapping(row)["event_id"]) for row in warning_rows),
        accepted_event_count=event_count,
        sequence_continuity=continuity_weighted / event_count if event_count else 1.0,
        run_started_at=_utc(run["started_at"] or run["created_at"]),  # type: ignore[arg-type]
        run_completed_at=_utc(run["completed_at"]) if run["completed_at"] else None,  # type: ignore[arg-type]
    )


def load_existing_incidents(engine: Engine, run_id: str) -> tuple[IncidentGroup, ...]:
    with engine.connect() as connection:
        rows = connection.execute(
            text("""/* analytics:load-existing-incidents */
                SELECT i.id,i.run_id,i.version,i.window_start,i.window_end,s.signal_id
                FROM incidents i
                JOIN incident_signals s ON s.incident_id=i.id AND s.incident_version=i.version
                WHERE i.run_id=:run_id ORDER BY i.id,s.signal_id
            """),
            {"run_id": run_id},
        ).all()
    grouped: dict[str, tuple[Mapping[str, object], list[str]]] = {}
    for row in rows:
        mapped = _mapping(row)
        key = str(mapped["id"])
        grouped.setdefault(key, (mapped, []))[1].append(str(mapped["signal_id"]))
    return tuple(
        IncidentGroup(
            incident_id=incident_id,
            run_id=str(mapped["run_id"]),
            version=int(mapped["version"]),
            window_start=_utc(mapped["window_start"]),  # type: ignore[arg-type]
            window_end=_utc(mapped["window_end"]),  # type: ignore[arg-type]
            signal_ids=tuple(sorted(signal_ids)),
        )
        for incident_id, (mapped, signal_ids) in sorted(grouped.items())
    )


def load_existing_incident_statuses(engine: Engine, run_id: str) -> dict[str, str]:
    with engine.connect() as connection:
        rows = connection.execute(
            text("""/* analytics:load-existing-incident-statuses */
                SELECT id,status FROM incidents WHERE run_id=:run_id ORDER BY id
            """),
            {"run_id": run_id},
        ).all()
    return {str(_mapping(row)["id"]): str(_mapping(row)["status"]) for row in rows}


def _persist_correlation(connection: object, correlation: OperationalCorrelation) -> None:
    if correlation.evidence_id is not None:
        connection.execute(text("""/* analytics:persist-correlation-evidence */
            INSERT INTO analytical_evidence(
              id,evidence_version,run_id,owner_type,incident_id,incident_version,
              evidence_type,metric_key,value_json,unit,window_start,window_end,
              sample_size,method_version,query_hash)
            VALUES(:id,1,:run_id,'standalone',NULL,NULL,'association',:metric_key,
              CAST(:value_json AS jsonb),'ratio',:window_start,:window_end,:sample_size,
              :method_version,:query_hash)
            ON CONFLICT DO NOTHING
        """), {
            "id": correlation.evidence_id,
            "run_id": correlation.run_id,
            "metric_key": f"correlation.{correlation.measurement_name}.{correlation.outcome_metric}",
            "value_json": _canonical(correlation.coefficient),
            "window_start": correlation.window_start,
            "window_end": correlation.window_end,
            "sample_size": correlation.sample_size,
            "method_version": correlation.method_version,
            "query_hash": correlation.query_hash,
        })
        outcome_role = (
            "outcome_result"
            if correlation.outcome_metric == "failure_indicator"
            else "outcome_measurement"
        )
        for index, pair in enumerate(correlation.source_pairs):
            for role, event_id in (
                ("input_measurement", pair.input_event_id),
                (outcome_role, pair.outcome_event_id),
            ):
                connection.execute(text("""/* analytics:persist-correlation-source */
                    INSERT INTO analytical_evidence_sources(
                      evidence_id,evidence_version,pair_index,source_role,accepted_event_id)
                    VALUES(:evidence_id,1,:pair_index,:source_role,:accepted_event_id)
                    ON CONFLICT DO NOTHING
                """), {
                    "evidence_id": correlation.evidence_id,
                    "pair_index": index,
                    "source_role": role,
                    "accepted_event_id": event_id,
                })
    connection.execute(text("""/* analytics:persist-correlation */
        INSERT INTO correlation_results(
          id,run_id,station_id,measurement_name,outcome_metric,method,coefficient,p_value,
          sample_size,window_start,window_end,filters_json,method_version,query_hash,
          evidence_id,evidence_version)
        VALUES(:id,:run_id,:station_id,:measurement_name,:outcome_metric,:method,
          :coefficient,:p_value,:sample_size,:window_start,:window_end,CAST(:filters_json AS jsonb),
          :method_version,:query_hash,:evidence_id,:evidence_version)
        ON CONFLICT DO NOTHING
    """), {
        "id": correlation.correlation_id,
        "run_id": correlation.run_id,
        "station_id": correlation.station_id,
        "measurement_name": correlation.measurement_name,
        "outcome_metric": correlation.outcome_metric,
        "method": correlation.method,
        "coefficient": correlation.coefficient,
        "p_value": correlation.p_value,
        "sample_size": correlation.sample_size,
        "window_start": correlation.window_start,
        "window_end": correlation.window_end,
        "filters_json": _canonical({"lot_ids": correlation.lot_ids, "site_ids": correlation.site_ids}),
        "method_version": correlation.method_version,
        "query_hash": correlation.query_hash,
        "evidence_id": correlation.evidence_id,
        "evidence_version": correlation.evidence_version,
    })


def persist_operational_analysis(engine: Engine, analysis: OperationalAnalysis) -> None:
    """Idempotently persist immutable/versioned analytics into Stage 3 tables."""

    if analysis.window_start is None or analysis.window_end is None:
        return
    with engine.begin() as connection:
        result_signal_event_ids = {
            event_id
            for signal in analysis.signals
            if signal.signal_type in {"site_yield_gap", "failure_count_trigger"}
            for event_id in signal.source_event_ids
        }
        result_signal_event_ids.update(
            pair.outcome_event_id
            for correlation in analysis.correlations
            for pair in correlation.source_pairs
        )
        for signal in analysis.signals:
            connection.execute(text("""/* analytics:persist-signal */
                INSERT INTO anomaly_signals(
                  id,run_id,station_id,signal_type,measurement_name,window_start,window_end,
                  observed_value,threshold_value,sample_size,source_query_json,
                  detector_config_json,method_version,status)
                VALUES(:id,:run_id,:station_id,:signal_type,:measurement_name,:window_start,
                  :window_end,:observed_value,:threshold_value,:sample_size,
                  CAST(:source_query_json AS jsonb),CAST(:detector_config_json AS jsonb),
                  :method_version,'active')
                ON CONFLICT (id) DO NOTHING
            """), {
                "id": signal.signal_id,
                "run_id": signal.run_id,
                "station_id": signal.station_id,
                "signal_type": signal.signal_type,
                "measurement_name": signal.measurement_name,
                "window_start": signal.window_start,
                "window_end": signal.window_end,
                "observed_value": signal.observed_value,
                "threshold_value": signal.threshold_value,
                "sample_size": signal.sample_size,
                "source_query_json": _canonical({
                    "filters": dict(signal.source_query.filters),
                    "measurement_name": signal.source_query.measurement_name,
                    "query_version": signal.source_query.query_version,
                    "run_id": signal.source_query.run_id,
                    "station_id": signal.source_query.station_id,
                    "source_event_ids": signal.source_event_ids,
                }),
                "detector_config_json": signal.detector_config.canonical_json,
                "method_version": signal.method_version,
            })
        for incident in analysis.incidents:
            group = incident.group
            connection.execute(text("""/* analytics:persist-incident */
                INSERT INTO incidents(
                  id,run_id,title_key,severity,status,window_start,window_end,version,
                  affected_count,affected_lot_ids,affected_site_ids)
                VALUES(:id,:run_id,'incident.deterministic_anomaly',:severity,'open',
                  :window_start,:window_end,:version,:affected_count,
                  CAST(:affected_lot_ids AS jsonb),CAST(:affected_site_ids AS jsonb))
                ON CONFLICT (id) DO UPDATE SET
                  window_start=EXCLUDED.window_start,window_end=EXCLUDED.window_end,
                  version=EXCLUDED.version,severity=EXCLUDED.severity,
                  affected_count=EXCLUDED.affected_count,
                  affected_lot_ids=EXCLUDED.affected_lot_ids,
                  affected_site_ids=EXCLUDED.affected_site_ids,updated_at=now()
                WHERE incidents.version < EXCLUDED.version
            """), {
                "id": group.incident_id,
                "run_id": group.run_id,
                "severity": incident.severity,
                "window_start": group.window_start,
                "window_end": group.window_end,
                "version": group.version,
                "affected_count": len(incident.affected_device_ids),
                "affected_lot_ids": _canonical(incident.affected_lot_ids),
                "affected_site_ids": _canonical(incident.affected_site_ids),
            })
            current = connection.execute(text("""/* analytics:lock-current-incident */
                SELECT version FROM incidents WHERE id=:incident_id FOR UPDATE
            """), {"incident_id": group.incident_id}).first()
            if current is None or int(current.version) != group.version:
                # The analysis was computed before a concurrent workflow or
                # regroup version won ownership.  Never write its derived rows
                # into that different immutable snapshot; the next refresh
                # will recompute from the now-current version.
                continue
            current_snapshot = connection.execute(text("""/* analytics:current-incident-snapshot */
                SELECT
                  EXISTS(
                    SELECT 1 FROM candidate_scores c
                    WHERE c.incident_id=:incident_id
                      AND c.incident_version=:incident_version
                  ) AS has_candidates,
                  EXISTS(
                    SELECT 1 FROM analytical_evidence e
                    WHERE e.owner_type='incident' AND e.incident_id=:incident_id
                      AND e.incident_version=:incident_version
                  ) AS has_evidence,
                  (
                    (
                      SELECT count(*)=1
                        AND count(*) FILTER (WHERE hypothesis='INSUFFICIENT_EVIDENCE')=1
                      FROM candidate_scores c
                      WHERE c.incident_id=:incident_id
                        AND c.incident_version=:incident_version
                    )
                    OR
                    (
                      SELECT count(*)=5 AND count(DISTINCT hypothesis)=5
                        AND count(*) FILTER (
                          WHERE hypothesis IN (
                            'PKG_ALIGNMENT_DRIFT','HANDLER_CONTACT_DEGRADATION',
                            'HANDLER_THERMAL_INSTABILITY','TESTER_CALIBRATION_OFFSET',
                            'UPSTREAM_LOT_QUALITY'
                          )
                        )=5
                      FROM candidate_scores c
                      WHERE c.incident_id=:incident_id
                        AND c.incident_version=:incident_version
                    )
                  ) AS candidate_set_complete,
                  NOT EXISTS(
                    SELECT 1
                    FROM candidate_scores c
                    CROSS JOIN LATERAL jsonb_array_elements_text(c.evidence_ids) owned(evidence_id)
                    WHERE c.incident_id=:incident_id
                      AND c.incident_version=:incident_version
                      AND 1<>(
                        SELECT count(*) FROM analytical_evidence e
                        WHERE e.owner_type='incident'
                          AND e.incident_id=c.incident_id
                          AND e.incident_version=c.incident_version
                          AND e.id=owned.evidence_id
                      )
                  ) AS all_candidate_evidence_owned_uniquely
            """), {
                "incident_id": group.incident_id,
                "incident_version": group.version,
            }).first()
            if (
                current_snapshot is not None
                and bool(current_snapshot.has_candidates)
                and bool(current_snapshot.has_evidence)
                and bool(current_snapshot.candidate_set_complete)
                and bool(current_snapshot.all_candidate_evidence_owned_uniquely)
            ):
                # A complete current snapshot is authoritative and immutable.
                # Skip the *whole* incident-owned set, including signal links,
                # so an asynchronous same-version recomputation cannot append
                # evidence beside copied candidates or create a regroup race.
                continue
            for signal_id in group.signal_ids:
                connection.execute(text("""/* analytics:persist-incident-signal */
                    INSERT INTO incident_signals(incident_id,incident_version,signal_id)
                    VALUES(:incident_id,:incident_version,:signal_id) ON CONFLICT DO NOTHING
                """), {
                    "incident_id": group.incident_id,
                    "incident_version": group.version,
                    "signal_id": signal_id,
                })
            for evidence in incident.evidence:
                connection.execute(text("""/* analytics:persist-evidence */
                    INSERT INTO analytical_evidence(
                      id,evidence_version,run_id,owner_type,incident_id,incident_version,
                      evidence_type,metric_key,value_json,unit,window_start,window_end,
                      sample_size,method_version,query_hash)
                    VALUES(:id,:evidence_version,:run_id,'incident',:incident_id,
                      :incident_version,:evidence_type,:metric_key,CAST(:value_json AS jsonb),
                      :unit,:window_start,:window_end,:sample_size,:method_version,:query_hash)
                    ON CONFLICT DO NOTHING
                """), {
                    "id": evidence.evidence_id,
                    "evidence_version": evidence.evidence_version,
                    "run_id": evidence.run_id,
                    "incident_id": evidence.incident_id,
                    "incident_version": evidence.incident_version,
                    "evidence_type": evidence.evidence_type.value,
                    "metric_key": evidence.metric_key,
                    "value_json": _canonical(evidence.value),
                    "unit": evidence.unit,
                    "window_start": evidence.window_start,
                    "window_end": evidence.window_end,
                    "sample_size": evidence.sample_size,
                    "method_version": evidence.method_version,
                    "query_hash": evidence.query_hash,
                })
                connection.execute(text("""/* analytics:persist-incident-evidence */
                    INSERT INTO incident_evidence(
                      id,incident_id,incident_version,evidence_type,title_key,claim,value_json,
                      source_query_json,source_event_ids,window_start,window_end,method_version)
                    VALUES(:id,:incident_id,:incident_version,:evidence_type,:title_key,:claim,
                      CAST(:value_json AS jsonb),CAST(:source_query_json AS jsonb),
                      CAST(:source_event_ids AS jsonb),:window_start,:window_end,:method_version)
                    ON CONFLICT DO NOTHING
                """), {
                    "id": evidence.evidence_id,
                    "incident_id": evidence.incident_id,
                    "incident_version": evidence.incident_version,
                    "evidence_type": evidence.evidence_type.value,
                    "title_key": f"evidence.{evidence.evidence_type.value}",
                    "claim": evidence.metric_key,
                    "value_json": _canonical({"value": evidence.value, "unit": evidence.unit}),
                    "source_query_json": _canonical({
                        "query_hash": evidence.query_hash,
                        "query_version": ANALYTICS_QUERY_VERSION,
                        "source": "accepted_operational_events",
                    }),
                    "source_event_ids": _canonical(evidence.source_event_ids),
                    "window_start": evidence.window_start,
                    "window_end": evidence.window_end,
                    "method_version": evidence.method_version,
                })
                evidence_hypothesis = Hypothesis(evidence.metric_key.rsplit(".", 1)[0].upper())
                primary_correlation = (
                    _candidate_primary_correlation(evidence_hypothesis, analysis.correlations)
                    if evidence.evidence_type is EvidenceType.ASSOCIATION else None
                )
                if primary_correlation is not None:
                    outcome_role = (
                        "outcome_result"
                        if primary_correlation.outcome_metric == "failure_indicator"
                        else "outcome_measurement"
                    )
                    for index, pair in enumerate(primary_correlation.source_pairs):
                        for source_role, event_id in (
                            ("input_measurement", pair.input_event_id),
                            (outcome_role, pair.outcome_event_id),
                        ):
                            connection.execute(text("""/* analytics:persist-evidence-source */
                                INSERT INTO analytical_evidence_sources(
                                  evidence_id,evidence_version,pair_index,source_role,accepted_event_id)
                                VALUES(:evidence_id,:evidence_version,:pair_index,:source_role,:event_id)
                                ON CONFLICT DO NOTHING
                            """), {
                                "evidence_id": evidence.evidence_id,
                                "evidence_version": evidence.evidence_version,
                                "pair_index": index,
                                "source_role": source_role,
                                "event_id": event_id,
                            })
                    continue
                for index, event_id in enumerate(evidence.source_event_ids):
                    connection.execute(text("""/* analytics:persist-evidence-source */
                        INSERT INTO analytical_evidence_sources(
                          evidence_id,evidence_version,pair_index,source_role,accepted_event_id)
                        VALUES(:evidence_id,:evidence_version,:pair_index,:source_role,:event_id)
                        ON CONFLICT DO NOTHING
                    """), {
                        "evidence_id": evidence.evidence_id,
                        "evidence_version": evidence.evidence_version,
                        "pair_index": index,
                        "source_role": (
                            "outcome_result" if event_id in result_signal_event_ids
                            else "input_measurement"
                        ),
                        "event_id": event_id,
                    })
            for candidate in incident.candidates:
                components = candidate.components
                candidate_id = incident_candidate_identity(
                    incident_id=group.incident_id,
                    incident_version=group.version,
                    hypothesis=candidate.hypothesis.value,
                    score_version=candidate.score_version,
                )
                connection.execute(text("""/* analytics:persist-candidate */
                    INSERT INTO candidate_scores(
                      id,incident_id,incident_version,hypothesis,temporal_precedence,
                      affected_population_match,statistical_association,fault_signature_match,
                      data_quality_score,score,score_version,confidence_label,evidence_ids,
                      method_metadata)
                    VALUES(:id,:incident_id,:incident_version,:hypothesis,:temporal_precedence,
                      :affected_population_match,:statistical_association,:fault_signature_match,
                      :data_quality_score,:score,:score_version,:confidence_label,
                      CAST(:evidence_ids AS jsonb),CAST(:method_metadata AS jsonb))
                    ON CONFLICT DO NOTHING
                """), {
                    "id": candidate_id,
                    "incident_id": group.incident_id,
                    "incident_version": group.version,
                    "hypothesis": candidate.hypothesis.value,
                    "temporal_precedence": components.temporal_precedence,
                    "affected_population_match": components.affected_population_match,
                    "statistical_association": components.statistical_association,
                    "fault_signature_match": components.fault_signature_match,
                    "data_quality_score": components.data_quality_score,
                    "score": candidate.score,
                    "score_version": candidate.score_version,
                    "confidence_label": candidate.confidence_label,
                    "evidence_ids": _canonical(candidate.evidence_ids),
                    "method_metadata": _canonical({"operational_only": True, "score_version": candidate.score_version}),
                })
        for correlation in analysis.correlations:
            _persist_correlation(connection, correlation)
        for snapshot in analysis.kpis:
            metric = snapshot.value
            identity = {
                "definition_version": metric.definition_version,
                "group_dimension": snapshot.group_dimension,
                "group_value": snapshot.group_value,
                "metric": metric.metric,
                "run_id": analysis.run_id,
                "window_end": analysis.window_end.isoformat(),
                "window_start": analysis.window_start.isoformat(),
            }
            connection.execute(text("""/* analytics:persist-kpi */
                INSERT INTO kpi_snapshots(
                  id,run_id,window_start,window_end,group_dimension,group_value,metric_name,
                  numerator,denominator,value,definition_version)
                VALUES(:id,:run_id,:window_start,:window_end,:group_dimension,:group_value,
                  :metric_name,:numerator,:denominator,:value,:definition_version)
                ON CONFLICT DO NOTHING
            """), {
                "id": _token("kpi_", identity),
                "run_id": analysis.run_id,
                "window_start": analysis.window_start,
                "window_end": analysis.window_end,
                "group_dimension": snapshot.group_dimension,
                "group_value": snapshot.group_value,
                "metric_name": metric.metric,
                "numerator": metric.numerator,
                "denominator": metric.denominator,
                "value": metric.value,
                "definition_version": metric.definition_version,
            })


def persist_operational_correlation(engine: Engine, correlation: OperationalCorrelation) -> None:
    with engine.begin() as connection:
        _persist_correlation(connection, correlation)


def refresh_operational_analytics(engine: Engine, run_id: str) -> OperationalAnalysis | None:
    snapshot = load_operational_snapshot(engine, run_id)
    if snapshot is None:
        return None
    existing = load_existing_incidents(engine, run_id)
    statuses = load_existing_incident_statuses(engine, run_id)
    analysis = analyze_operational_snapshot(
        snapshot,
        existing_incidents=existing,
        incident_statuses=statuses,
    )
    persist_operational_analysis(engine, analysis)
    return analysis
