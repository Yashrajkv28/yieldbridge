"""Authoritative ``kpi-v1`` calculations over accepted-result projections."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from math import isfinite
from typing import Literal, Sequence

from .models import DataStatus


ELECTRICAL_REJECT_CODES = frozenset(
    {
        "LEAKAGE_HIGH",
        "ON_RESISTANCE_HIGH",
        "BREAKDOWN_LOW",
        "FORWARD_VOLTAGE_OUT_OF_RANGE",
        "THERMAL_RESISTANCE_HIGH",
    }
)


@dataclass(frozen=True, slots=True)
class FinalTestResult:
    device_id: str
    site_id: int
    result: Literal["pass", "fail"]
    failure_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.device_id or self.site_id not in {1, 2, 3, 4}:
            raise ValueError("valid device_id and site_id are required")
        if self.result == "pass" and self.failure_codes:
            raise ValueError("passing results cannot contain failure codes")
        if self.result == "fail" and not self.failure_codes:
            raise ValueError("failing results require a failure code")


@dataclass(frozen=True, slots=True)
class KpiValue:
    metric: Literal[
        "overall_yield",
        "first_pass_yield",
        "throughput",
        "station_utilization",
        "active_incidents",
        "site_yield",
        "electrical_reject_rate",
    ]
    value: float | None
    unit: Literal["ratio", "devices_per_sim_hour", "count"]
    numerator: float | int | None
    denominator: float | int | None
    data_status: DataStatus
    definition_version: str = field(default="kpi-v1", init=False)

    def __post_init__(self) -> None:
        if self.value is not None and not isfinite(self.value):
            raise ValueError("KPI value must be finite or None")
        if self.data_status == "available" and self.value is None:
            raise ValueError("available KPI requires a value")
        if self.data_status == "insufficient_data" and self.value is not None:
            raise ValueError("insufficient KPI must have a null value")


def _ratio(metric: str, numerator: int, denominator: int) -> KpiValue:
    if denominator < 0 or numerator < 0 or numerator > denominator:
        raise ValueError("ratio counts are invalid")
    return KpiValue(
        metric=metric,  # type: ignore[arg-type]
        value=numerator / denominator if denominator else None,
        unit="ratio",
        numerator=numerator,
        denominator=denominator,
        data_status="available" if denominator else "insufficient_data",
    )


def overall_yield(results: Sequence[FinalTestResult]) -> KpiValue:
    return _ratio("overall_yield", sum(item.result == "pass" for item in results), len(results))


def first_pass_yield(results: Sequence[FinalTestResult]) -> KpiValue:
    """MVP has exactly one final test per device, so this is the first/only pass."""

    return _ratio("first_pass_yield", sum(item.result == "pass" for item in results), len(results))


def site_yield(results: Sequence[FinalTestResult], site_id: int) -> KpiValue:
    if site_id not in {1, 2, 3, 4}:
        raise ValueError("site_id must be 1..4")
    selected = tuple(item for item in results if item.site_id == site_id)
    return _ratio("site_yield", sum(item.result == "pass" for item in selected), len(selected))


def electrical_reject_rate(results: Sequence[FinalTestResult]) -> KpiValue:
    rejects = sum(bool(ELECTRICAL_REJECT_CODES.intersection(item.failure_codes)) for item in results)
    return _ratio("electrical_reject_rate", rejects, len(results))


def throughput(completed_results: int, window_start: datetime, window_end: datetime) -> KpiValue:
    if completed_results < 0:
        raise ValueError("completed_results must be non-negative")
    if (
        window_start.tzinfo is None
        or window_end.tzinfo is None
        or window_start.utcoffset() != timedelta(0)
        or window_end.utcoffset() != timedelta(0)
    ):
        raise ValueError("throughput window must be UTC")
    seconds = (window_end - window_start).total_seconds()
    if seconds < 0:
        raise ValueError("throughput window is reversed")
    simulated_hours = seconds / 3600
    return KpiValue(
        metric="throughput",
        value=completed_results / simulated_hours if simulated_hours else None,
        unit="devices_per_sim_hour",
        numerator=completed_results,
        denominator=simulated_hours,
        data_status="available" if simulated_hours else "insufficient_data",
    )


def station_utilization(running_seconds: float, observed_seconds: float) -> KpiValue:
    if not isfinite(running_seconds) or not isfinite(observed_seconds):
        raise ValueError("station durations must be finite")
    if observed_seconds < 0 or running_seconds < 0 or running_seconds > observed_seconds:
        raise ValueError("station durations are invalid")
    return KpiValue(
        metric="station_utilization",
        value=running_seconds / observed_seconds if observed_seconds else None,
        unit="ratio",
        numerator=running_seconds,
        denominator=observed_seconds,
        data_status="available" if observed_seconds else "insufficient_data",
    )


def active_incidents(statuses: Sequence[str]) -> KpiValue:
    count = sum(status in {"open", "acknowledged", "monitoring"} for status in statuses)
    return KpiValue(
        metric="active_incidents",
        value=float(count),
        unit="count",
        numerator=count,
        denominator=len(statuses),
        data_status="available",
    )
