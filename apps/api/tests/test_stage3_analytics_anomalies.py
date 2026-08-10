from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta

import pytest

from yieldbridge_api.analytics import (
    MeasurementPoint,
    ResultPoint,
    detect_alignment_change,
    detect_alignment_ewma,
    detect_contact_resistance_change,
    detect_failure_trigger,
    detect_site_yield_gap,
    detect_thermal_variability,
)


START = datetime(2026, 8, 6, tzinfo=UTC)


def _measurements(values: list[float | None], prefix: str = "evt_m") -> tuple[MeasurementPoint, ...]:
    return tuple(
        MeasurementPoint(START + timedelta(seconds=index), value, f"{prefix}{index}")
        for index, value in enumerate(values)
    )


def _results(passed_and_sites: list[tuple[bool, int]]) -> tuple[ResultPoint, ...]:
    return tuple(
        ResultPoint(START + timedelta(seconds=index), passed, site, f"evt_r{index}")
        for index, (passed, site) in enumerate(passed_and_sites)
    )


def test_alignment_change_requires_two_positive_20_plus_10_windows() -> None:
    points = _measurements([0.0] * 20 + [10.0] * 11)
    signal = detect_alignment_change(points, run_id="run_A")
    assert signal is not None
    assert signal.sample_size == 31
    assert signal.observed_value == pytest.approx(9.5)
    assert signal.threshold_value == 3.0
    assert signal.method_version.startswith("alignment-change-v1+cfg-")
    assert signal.method_version == signal.detector_config.method_version
    assert signal.source_query.measurement_name == "alignment_error_um"
    assert len(signal.source_event_ids) == 31
    assert signal.source_event_ids == tuple(f"evt_m{index}" for index in range(31))
    assert signal.simulated is True


def test_alignment_change_exact_minimum_and_normal_control_do_not_signal() -> None:
    assert detect_alignment_change(_measurements([0.0] * 20 + [10.0] * 10), run_id="run_A") is None
    assert detect_alignment_change(_measurements([3.0] * 31), run_id="run_normal") is None


def test_alignment_missing_value_breaks_required_consecutive_windows() -> None:
    values: list[float | None] = [0.0] * 20 + [10.0] * 11
    values[-1] = None
    assert detect_alignment_change(_measurements(values), run_id="run_A") is None


def test_alignment_ewma_positive_negative_and_insufficient_cases() -> None:
    positive = detect_alignment_ewma(
        _measurements([3.0] * 20 + [20.0]),
        run_id="run_A",
        control_limit=6.0,
        smoothing=0.30,
    )
    assert positive is not None
    assert positive.observed_value == pytest.approx(8.1)
    assert positive.method_version.startswith("alignment-ewma-v1+cfg-")
    assert detect_alignment_ewma(_measurements([3.0] * 30), run_id="normal", control_limit=6.0) is None
    assert detect_alignment_ewma(_measurements([3.0] * 20), run_id="short", control_limit=6.0) is None


def test_thermal_rolling_sd_exact_gate_and_normal_false_signal_control() -> None:
    signal = detect_thermal_variability(_measurements([15.0, 35.0] * 8), run_id="run_T")
    assert signal is not None
    assert signal.sample_size == 16
    assert signal.observed_value == pytest.approx(10.32795559)
    assert signal.threshold_value == 5.0
    assert detect_thermal_variability(_measurements([25.0] * 16), run_id="normal") is None


def test_thermal_requires_twelve_valid_values_inside_sixteen_positions() -> None:
    insufficient = [15.0, 35.0] * 5 + [None] * 6
    assert detect_thermal_variability(_measurements(insufficient), run_id="run_T") is None
    exact = [15.0, 35.0] * 6 + [None] * 4
    signal = detect_thermal_variability(_measurements(exact), run_id="run_T")
    assert signal is not None
    assert signal.sample_size == 12


def test_contact_resistance_drift_is_site3_operational_evidence() -> None:
    signal = detect_contact_resistance_change(
        _measurements([35.0] * 20 + [50.0] * 11, prefix="evt_contact"),
        run_id="run_contact",
    )
    assert signal is not None
    assert signal.station_id == "TST-01"
    assert signal.measurement_name == "socket_contact_resistance_mohm"
    assert signal.source_query.filters == (("site_id", "3"),)
    assert ("site_id", 3) in signal.detector_config.parameters
    assert signal.sample_size == 31
    assert len(signal.source_event_ids) == 31
    assert signal.method_version.startswith("contact-resistance-change-v1+cfg-")


def test_contact_resistance_drift_exact_minimum_normal_and_missing_controls() -> None:
    assert detect_contact_resistance_change(
        _measurements([35.0] * 20 + [50.0] * 10), run_id="short"
    ) is None
    assert detect_contact_resistance_change(_measurements([35.0] * 31), run_id="normal") is None
    assert detect_contact_resistance_change(
        _measurements([35.0] * 20 + [41.0] * 11), run_id="normal_noise_control"
    ) is None
    missing: list[float | None] = [35.0] * 20 + [50.0] * 11
    missing[-1] = None
    assert detect_contact_resistance_change(_measurements(missing), run_id="missing") is None


def test_site_yield_gap_requires_minima_gap_and_nonoverlapping_wilson_intervals() -> None:
    signal = detect_site_yield_gap(
        _results([(False, 3)] * 20 + [(True, 1)] * 40),
        run_id="run_C",
        candidate_site_id=3,
    )
    assert signal is not None
    assert signal.observed_value == 1.0
    assert signal.sample_size == 60
    assert signal.source_query.filters == (("candidate_site_id", "3"),)


def test_site_yield_gap_insufficient_and_normal_controls_do_not_signal() -> None:
    too_short = _results([(False, 3)] * 19 + [(True, 1)] * 40)
    assert detect_site_yield_gap(too_short, run_id="short", candidate_site_id=3) is None
    normal = _results([(True, 3)] * 16 + [(False, 3)] * 4 + [(True, 1)] * 32 + [(False, 1)] * 8)
    assert detect_site_yield_gap(normal, run_id="normal", candidate_site_id=3) is None


def test_failure_trigger_is_five_in_latest_eight_not_cause_evidence() -> None:
    signal = detect_failure_trigger(
        _results([(False, 1)] * 5 + [(True, 2)] * 3),
        run_id="run_alarm",
    )
    assert signal is not None
    assert signal.observed_value == 5.0
    assert signal.sample_size == 8
    assert signal.signal_type == "failure_count_trigger"
    assert signal.method_version.startswith("failure-5-of-8-v1+cfg-")
    assert detect_failure_trigger(_results([(False, 1)] * 4 + [(True, 2)] * 4), run_id="normal") is None
    assert detect_failure_trigger(_results([(False, 1)] * 7), run_id="short") is None


def test_detectors_reject_nonchronological_input() -> None:
    points = list(_measurements([1.0] * 31))
    points[0], points[1] = points[1], points[0]
    with pytest.raises(ValueError):
        detect_alignment_change(points, run_id="run_bad")


def test_canonical_config_is_explicit_frozen_and_stably_serialized() -> None:
    signal = detect_thermal_variability(_measurements([15.0, 35.0] * 8), run_id="run_cfg")
    assert signal is not None
    assert signal.detector_config.canonical_json == (
        '{"base_method_version":"thermal-rolling-sd-v1","parameters":'
        '{"minimum_valid":12,"rolling_window_size":16,"sd_threshold":5.0}}'
    )
    assert len(signal.detector_config.config_token) == 16
    with pytest.raises(FrozenInstanceError):
        signal.detector_config.base_method_version = "changed"  # type: ignore[misc]


def test_config_changes_cannot_collide_for_identical_source_events() -> None:
    alignment_points = _measurements([0.0] * 20 + [10.0] * 11)
    alignment_a = detect_alignment_change(alignment_points, run_id="run_A", absolute_threshold=3.0)
    alignment_b = detect_alignment_change(alignment_points, run_id="run_A", absolute_threshold=4.0)
    alignment_window = detect_alignment_change(
        alignment_points,
        run_id="run_A",
        baseline_size=20,
        current_size=9,
        required_consecutive_windows=3,
    )
    contact_points = _measurements([35.0] * 20 + [50.0] * 11, prefix="evt_cfg_contact")
    contact_a = detect_contact_resistance_change(
        contact_points, run_id="run_C", absolute_threshold=3.0
    )
    contact_b = detect_contact_resistance_change(
        contact_points, run_id="run_C", absolute_threshold=4.0
    )

    ewma_points = _measurements([3.0] * 20 + [20.0])
    ewma_a = detect_alignment_ewma(ewma_points, run_id="run_E", control_limit=6.0, smoothing=0.3)
    ewma_b = detect_alignment_ewma(ewma_points, run_id="run_E", control_limit=6.0, smoothing=0.4)

    thermal_points = _measurements([15.0, 35.0] * 8)
    thermal_a = detect_thermal_variability(thermal_points, run_id="run_T", sd_threshold=5.0)
    thermal_b = detect_thermal_variability(thermal_points, run_id="run_T", sd_threshold=6.0)

    site_results = _results([(False, 3)] * 20 + [(True, 1)] * 40)
    site_a = detect_site_yield_gap(site_results, run_id="run_S", candidate_site_id=3, gap_threshold=0.2)
    site_b = detect_site_yield_gap(site_results, run_id="run_S", candidate_site_id=3, gap_threshold=0.3)

    failure_results = _results([(False, 1)] * 5 + [(True, 2)] * 3)
    failure_a = detect_failure_trigger(failure_results, run_id="run_F", failure_threshold=5)
    failure_b = detect_failure_trigger(failure_results, run_id="run_F", failure_threshold=4)

    for left, right in (
        (alignment_a, alignment_b),
        (alignment_a, alignment_window),
        (contact_a, contact_b),
        (ewma_a, ewma_b),
        (thermal_a, thermal_b),
        (site_a, site_b),
        (failure_a, failure_b),
    ):
        assert left is not None and right is not None
        assert left.source_event_ids == right.source_event_ids
        assert left.detector_config.config_token != right.detector_config.config_token
        assert left.method_version != right.method_version
        assert left.signal_id != right.signal_id
