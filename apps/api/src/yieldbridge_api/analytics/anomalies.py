"""Frozen deterministic anomaly detectors for operational simulated data."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
import json
from math import isfinite
from statistics import fmean
from typing import Sequence

from .models import AnomalyRecord, DetectorConfig, DetectorParameter, MeasurementPoint, SourceQuery
from .statistics import sample_standard_deviation, wilson_interval


ALIGNMENT_METHOD_VERSION = "alignment-change-v1"
ALIGNMENT_EWMA_METHOD_VERSION = "alignment-ewma-v1"
CONTACT_METHOD_VERSION = "contact-resistance-change-v1"
THERMAL_METHOD_VERSION = "thermal-rolling-sd-v1"
SITE_GAP_METHOD_VERSION = "site-yield-gap-v1"
FAILURE_TRIGGER_METHOD_VERSION = "failure-5-of-8-v1"


@dataclass(frozen=True, slots=True)
class ResultPoint:
    timestamp: datetime
    passed: bool
    site_id: int
    source_event_id: str

    def __post_init__(self) -> None:
        if self.timestamp.tzinfo is None or self.timestamp.utcoffset() != timedelta(0):
            raise ValueError("timestamp must be UTC")
        if self.site_id not in {1, 2, 3, 4}:
            raise ValueError("site_id must be 1..4")
        if not self.source_event_id:
            raise ValueError("source_event_id is required")


def _validate_order(points: Sequence[MeasurementPoint | ResultPoint]) -> None:
    if any(left.timestamp > right.timestamp for left, right in zip(points, points[1:])):
        raise ValueError("points must be ordered by simulated timestamp")


def _config(base_method_version: str, **parameters: DetectorParameter) -> DetectorConfig:
    return DetectorConfig(base_method_version, tuple(sorted(parameters.items())))


def _signal_id(
    run_id: str,
    signal_type: str,
    source_event_ids: tuple[str, ...],
    config_token: str,
) -> str:
    payload = json.dumps(
        {
            "config_token": config_token,
            "run_id": run_id,
            "signal_type": signal_type,
            "source_event_ids": source_event_ids,
        },
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return "ana_" + sha256(payload).hexdigest()[:24].upper()


def _record(
    *,
    run_id: str,
    station_id: str | None,
    signal_type: str,
    measurement_name: str | None,
    points: Sequence[MeasurementPoint | ResultPoint],
    sample_size: int,
    observed: float,
    threshold: float,
    detector_config: DetectorConfig,
    filters: tuple[tuple[str, str], ...] = (),
) -> AnomalyRecord:
    source_ids = tuple(point.source_event_id for point in points)
    return AnomalyRecord(
        signal_id=_signal_id(run_id, signal_type, source_ids, detector_config.config_token),
        run_id=run_id,
        station_id=station_id,
        signal_type=signal_type,
        measurement_name=measurement_name,
        window_start=points[0].timestamp,
        window_end=points[-1].timestamp,
        sample_size=sample_size,
        observed_value=observed,
        threshold_value=threshold,
        method_version=detector_config.method_version,
        detector_config=detector_config,
        source_query=SourceQuery(
            run_id=run_id,
            station_id=station_id,
            measurement_name=measurement_name,
            filters=tuple(sorted(filters)),
        ),
        source_event_ids=source_ids,
    )


def _detect_rising_mean_change(
    points: Sequence[MeasurementPoint],
    *,
    run_id: str,
    station_id: str,
    signal_type: str,
    measurement_name: str,
    base_method_version: str,
    baseline_size: int,
    current_size: int,
    absolute_threshold: float,
    standard_error_multiplier: float,
    required_consecutive_windows: int,
    filters: tuple[tuple[str, str], ...] = (),
    extra_config: tuple[tuple[str, DetectorParameter], ...] = (),
) -> AnomalyRecord | None:
    _validate_order(points)
    if baseline_size < 2 or current_size < 1 or required_consecutive_windows < 1:
        raise ValueError("window sizes are invalid")
    if (
        not isfinite(absolute_threshold)
        or not isfinite(standard_error_multiplier)
        or absolute_threshold < 0
        or standard_error_multiplier < 0
    ):
        raise ValueError("mean-change thresholds must be finite and non-negative")
    window_size = baseline_size + current_size
    if len(points) < window_size + required_consecutive_windows - 1:
        return None

    decisions: list[tuple[int, float, float]] = []
    for end in range(window_size, len(points) + 1):
        window = points[end - window_size : end]
        if any(point.value is None for point in window):
            decisions.append((end, 0.0, float("inf")))
            continue
        baseline = tuple(float(point.value) for point in window[:baseline_size])
        current = tuple(float(point.value) for point in window[baseline_size:])
        baseline_sd = sample_standard_deviation(baseline)
        assert baseline_sd is not None
        threshold = max(
            absolute_threshold,
            standard_error_multiplier * baseline_sd / (baseline_size**0.5),
        )
        decisions.append((end, fmean(current) - fmean(baseline), threshold))

    recent = decisions[-required_consecutive_windows:]
    if len(recent) != required_consecutive_windows or not all(observed > threshold for _, observed, threshold in recent):
        return None
    end, observed, threshold = recent[-1]
    first_decision_end = recent[0][0]
    selected = points[first_decision_end - window_size : end]
    detector_config = DetectorConfig(
        base_method_version,
        tuple(
            sorted(
                (
                    ("absolute_threshold", absolute_threshold),
                    ("baseline_size", baseline_size),
                    ("current_size", current_size),
                    ("required_consecutive_windows", required_consecutive_windows),
                    ("standard_error_multiplier", standard_error_multiplier),
                    *extra_config,
                )
            )
        ),
    )
    return _record(
        run_id=run_id,
        station_id=station_id,
        signal_type=signal_type,
        measurement_name=measurement_name,
        points=selected,
        sample_size=len(selected),
        observed=observed,
        threshold=threshold,
        detector_config=detector_config,
        filters=filters,
    )


def detect_alignment_change(
    points: Sequence[MeasurementPoint],
    *,
    run_id: str,
    baseline_size: int = 20,
    current_size: int = 10,
    absolute_threshold: float = 3.0,
    standard_error_multiplier: float = 3.0,
    required_consecutive_windows: int = 2,
) -> AnomalyRecord | None:
    """Return the latest positive PKG-01 alignment drift signal."""

    return _detect_rising_mean_change(
        points,
        run_id=run_id,
        station_id="PKG-01",
        signal_type="alignment_mean_change",
        measurement_name="alignment_error_um",
        base_method_version=ALIGNMENT_METHOD_VERSION,
        baseline_size=baseline_size,
        current_size=current_size,
        absolute_threshold=absolute_threshold,
        standard_error_multiplier=standard_error_multiplier,
        required_consecutive_windows=required_consecutive_windows,
    )


def detect_contact_resistance_change(
    points: Sequence[MeasurementPoint],
    *,
    run_id: str,
    baseline_size: int = 20,
    current_size: int = 10,
    absolute_threshold: float = 8.0,
    standard_error_multiplier: float = 3.0,
    required_consecutive_windows: int = 2,
) -> AnomalyRecord | None:
    """Detect site-3 TST-01 contact-resistance drift from filtered points.

    The caller supplies only accepted site-3 operational measurements.  Site 3
    is recorded in both query provenance and canonical detector configuration;
    no simulator scenario or hidden truth is an input.
    """

    return _detect_rising_mean_change(
        points,
        run_id=run_id,
        station_id="TST-01",
        signal_type="contact_resistance_mean_change",
        measurement_name="socket_contact_resistance_mohm",
        base_method_version=CONTACT_METHOD_VERSION,
        baseline_size=baseline_size,
        current_size=current_size,
        absolute_threshold=absolute_threshold,
        standard_error_multiplier=standard_error_multiplier,
        required_consecutive_windows=required_consecutive_windows,
        filters=(("site_id", "3"),),
        extra_config=(("site_id", 3),),
    )


def detect_alignment_ewma(
    points: Sequence[MeasurementPoint],
    *,
    run_id: str,
    control_limit: float,
    smoothing: float = 0.30,
    baseline_size: int = 20,
) -> AnomalyRecord | None:
    """Detect a configured absolute upper EWMA limit after a valid baseline."""

    _validate_order(points)
    if baseline_size < 2 or len(points) <= baseline_size:
        return None
    if not isfinite(control_limit):
        raise ValueError("EWMA control_limit must be finite")
    if not isfinite(smoothing) or not 0 < smoothing <= 1:
        raise ValueError("EWMA smoothing must be in (0, 1]")
    if any(point.value is None for point in points[:baseline_size]):
        return None
    ewma = fmean(float(point.value) for point in points[:baseline_size])
    detector_config = _config(
        ALIGNMENT_EWMA_METHOD_VERSION,
        baseline_size=baseline_size,
        control_limit=control_limit,
        smoothing=smoothing,
    )
    for index, point in enumerate(points[baseline_size:], start=baseline_size):
        if point.value is None:
            continue
        ewma = smoothing * float(point.value) + (1 - smoothing) * ewma
        if ewma > control_limit:
            selected = points[: index + 1]
            valid_count = sum(item.value is not None for item in selected)
            return _record(
                run_id=run_id,
                station_id="PKG-01",
                signal_type="alignment_ewma_high",
                measurement_name="alignment_error_um",
                points=selected,
                sample_size=valid_count,
                observed=ewma,
                threshold=control_limit,
                detector_config=detector_config,
            )
    return None


def detect_thermal_variability(
    points: Sequence[MeasurementPoint],
    *,
    run_id: str,
    window_size: int = 16,
    minimum_valid: int = 12,
    sd_threshold: float = 5.0,
) -> AnomalyRecord | None:
    _validate_order(points)
    if window_size < 2 or minimum_valid < 2 or minimum_valid > window_size:
        raise ValueError("thermal window configuration is invalid")
    if not isfinite(sd_threshold) or sd_threshold < 0:
        raise ValueError("thermal threshold must be non-negative")
    if len(points) < window_size:
        return None
    window = points[-window_size:]
    valid = tuple(float(point.value) for point in window if point.value is not None)
    if len(valid) < minimum_valid:
        return None
    observed = sample_standard_deviation(valid)
    assert observed is not None
    if observed <= sd_threshold:
        return None
    detector_config = _config(
        THERMAL_METHOD_VERSION,
        minimum_valid=minimum_valid,
        rolling_window_size=window_size,
        sd_threshold=sd_threshold,
    )
    return _record(
        run_id=run_id,
        station_id="TST-01",
        signal_type="thermal_rolling_sd_high",
        measurement_name="chamber_temperature_c",
        points=window,
        sample_size=len(valid),
        observed=observed,
        threshold=sd_threshold,
        detector_config=detector_config,
    )


def detect_site_yield_gap(
    results: Sequence[ResultPoint],
    *,
    run_id: str,
    candidate_site_id: int,
    minimum_site_results: int = 20,
    minimum_comparison_results: int = 40,
    gap_threshold: float = 0.20,
) -> AnomalyRecord | None:
    _validate_order(results)
    if candidate_site_id not in {1, 2, 3, 4}:
        raise ValueError("candidate_site_id must be 1..4")
    if minimum_site_results < 1 or minimum_comparison_results < 1:
        raise ValueError("site-yield minimum samples must be positive")
    if not isfinite(gap_threshold) or not 0 <= gap_threshold <= 1:
        raise ValueError("site-yield gap threshold must be finite in [0,1]")
    candidate = tuple(item for item in results if item.site_id == candidate_site_id)
    comparison = tuple(item for item in results if item.site_id != candidate_site_id)
    if len(candidate) < minimum_site_results or len(comparison) < minimum_comparison_results:
        return None
    candidate_passes = sum(item.passed for item in candidate)
    comparison_passes = sum(item.passed for item in comparison)
    candidate_yield = candidate_passes / len(candidate)
    comparison_yield = comparison_passes / len(comparison)
    observed = abs(candidate_yield - comparison_yield)
    candidate_interval = wilson_interval(candidate_passes, len(candidate))
    comparison_interval = wilson_interval(comparison_passes, len(comparison))
    assert candidate_interval is not None and comparison_interval is not None
    nonoverlap = candidate_interval[1] < comparison_interval[0] or comparison_interval[1] < candidate_interval[0]
    if observed <= gap_threshold or not nonoverlap:
        return None
    detector_config = _config(
        SITE_GAP_METHOD_VERSION,
        candidate_site_id=candidate_site_id,
        gap_threshold=gap_threshold,
        minimum_comparison_results=minimum_comparison_results,
        minimum_site_results=minimum_site_results,
        wilson_confidence=0.95,
    )
    return _record(
        run_id=run_id,
        station_id="TST-01",
        signal_type="site_yield_gap",
        measurement_name=None,
        points=results,
        sample_size=len(candidate) + len(comparison),
        observed=observed,
        threshold=gap_threshold,
        detector_config=detector_config,
        filters=(("candidate_site_id", str(candidate_site_id)),),
    )


def detect_failure_trigger(
    results: Sequence[ResultPoint],
    *,
    run_id: str,
    window_size: int = 8,
    failure_threshold: int = 5,
) -> AnomalyRecord | None:
    _validate_order(results)
    if window_size < 1 or not 1 <= failure_threshold <= window_size:
        raise ValueError("failure trigger configuration is invalid")
    if len(results) < window_size:
        return None
    window = results[-window_size:]
    failures = sum(not item.passed for item in window)
    if failures < failure_threshold:
        return None
    detector_config = _config(
        FAILURE_TRIGGER_METHOD_VERSION,
        failure_threshold=failure_threshold,
        latest_results_window_size=window_size,
    )
    return _record(
        run_id=run_id,
        station_id="TST-02",
        signal_type="failure_count_trigger",
        measurement_name=None,
        points=window,
        sample_size=window_size,
        observed=float(failures),
        threshold=float(failure_threshold),
        detector_config=detector_config,
    )
