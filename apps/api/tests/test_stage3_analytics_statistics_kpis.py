from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from yieldbridge_api.analytics import (
    FinalTestResult,
    active_incidents,
    electrical_reject_rate,
    first_pass_yield,
    overall_yield,
    pearson,
    sample_standard_deviation,
    site_yield,
    spearman,
    station_utilization,
    two_sided_correlation_p_value,
    throughput,
    wilson_interval,
)


def test_sample_sd_uses_n_minus_one_hand_fixture() -> None:
    assert sample_standard_deviation([1.0, 2.0, 3.0]) == pytest.approx(1.0)
    assert sample_standard_deviation([1.0]) is None


def test_wilson_95_interval_hand_fixture_and_empty_behavior() -> None:
    interval = wilson_interval(50, 100)
    assert interval is not None
    assert interval == pytest.approx((0.40383153, 0.59616847), abs=1e-8)
    assert wilson_interval(0, 0) is None


def test_wilson_rejects_impossible_counts() -> None:
    with pytest.raises(ValueError):
        wilson_interval(3, 2)


def test_pearson_is_bounded_and_requires_three_nonconstant_pairs() -> None:
    assert pearson([1, 2, 3], [2, 4, 6]).coefficient == pytest.approx(1.0)
    assert pearson([1, 2, 3], [6, 4, 2]).coefficient == pytest.approx(-1.0)
    assert pearson([1, 1, 1], [1, 2, 3]).data_status == "insufficient_data"
    assert pearson([1, 2], [2, 4]).coefficient is None


def test_spearman_uses_average_tie_ranks_and_is_bounded() -> None:
    statistic = spearman([1, 2, 2, 4], [4, 2, 2, 1])
    assert statistic.coefficient == pytest.approx(-1.0)
    assert statistic.sample_size == 4
    assert statistic.data_status == "available"


def test_correlation_rejects_unpaired_and_nonfinite_data() -> None:
    with pytest.raises(ValueError):
        pearson([1, 2, 3], [1, 2])
    with pytest.raises(ValueError):
        spearman([1, float("nan"), 3], [1, 2, 3])


def test_two_sided_correlation_p_value_hand_fixtures() -> None:
    assert two_sided_correlation_p_value(0.0, 10) == pytest.approx(1.0)
    assert two_sided_correlation_p_value(0.5, 10) == pytest.approx(0.14111328125)
    assert two_sided_correlation_p_value(-0.5, 10) == pytest.approx(0.14111328125)
    assert two_sided_correlation_p_value(1.0, 10) == 0.0
    assert two_sided_correlation_p_value(None, 10) is None
    assert two_sided_correlation_p_value(0.5, 2) is None
    with pytest.raises(ValueError):
        two_sided_correlation_p_value(1.1, 10)


def _results() -> tuple[FinalTestResult, ...]:
    return (
        FinalTestResult("D1", 1, "pass"),
        FinalTestResult("D2", 1, "fail", ("PKG_VISUAL_LOW",)),
        FinalTestResult("D3", 2, "fail", ("LEAKAGE_HIGH",)),
        FinalTestResult("D4", 2, "pass"),
    )


def test_yield_kpis_are_hand_computed_and_versioned() -> None:
    assert overall_yield(_results()).value == 0.5
    assert first_pass_yield(_results()).value == 0.5
    assert site_yield(_results(), 1).value == 0.5
    assert overall_yield(_results()).definition_version == "kpi-v1"


def test_electrical_reject_rate_excludes_visual_only_failure() -> None:
    metric = electrical_reject_rate(_results())
    assert metric.numerator == 1
    assert metric.denominator == 4
    assert metric.value == 0.25


def test_yield_kpis_return_null_for_empty_denominator() -> None:
    metric = overall_yield(())
    assert metric.value is None
    assert metric.numerator == 0
    assert metric.denominator == 0
    assert metric.data_status == "insufficient_data"
    assert site_yield((), 3).data_status == "insufficient_data"


def test_throughput_uses_simulated_duration_not_wall_clock() -> None:
    start = datetime(2026, 8, 6, tzinfo=UTC)
    metric = throughput(30, start, start + timedelta(minutes=30))
    assert metric.value == 60.0
    assert metric.denominator == 0.5
    assert metric.unit == "devices_per_sim_hour"
    assert throughput(30, start, start).data_status == "insufficient_data"


def test_station_utilization_and_active_incident_zero_semantics() -> None:
    assert station_utilization(15, 60).value == 0.25
    assert station_utilization(0, 0).value is None
    active = active_incidents(["resolved", "closed"])
    assert active.value == 0.0
    assert active.data_status == "available"


def test_invalid_kpi_inputs_fail_closed() -> None:
    with pytest.raises(ValueError):
        station_utilization(11, 10)
    with pytest.raises(ValueError):
        FinalTestResult("D1", 1, "pass", ("LEAKAGE_HIGH",))
