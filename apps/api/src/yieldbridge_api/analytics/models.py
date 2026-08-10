"""Immutable value objects shared by YieldBridge deterministic analytics.

The package deliberately contains no persistence, provider, or private simulator
truth dependencies.  Every object describes operational, simulated evidence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from hashlib import sha256
import json
from math import isfinite
from typing import Literal


DataStatus = Literal["available", "insufficient_data"]


def _is_utc(value: datetime) -> bool:
    return value.tzinfo is not None and value.utcoffset() == timedelta(0)


class Hypothesis(StrEnum):
    PKG_ALIGNMENT_DRIFT = "PKG_ALIGNMENT_DRIFT"
    HANDLER_CONTACT_DEGRADATION = "HANDLER_CONTACT_DEGRADATION"
    HANDLER_THERMAL_INSTABILITY = "HANDLER_THERMAL_INSTABILITY"
    TESTER_CALIBRATION_OFFSET = "TESTER_CALIBRATION_OFFSET"
    UPSTREAM_LOT_QUALITY = "UPSTREAM_LOT_QUALITY"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class EvidenceType(StrEnum):
    TEMPORAL = "temporal"
    POPULATION = "population"
    ASSOCIATION = "association"
    SIGNATURE = "signature"
    DATA_QUALITY = "data_quality"


@dataclass(frozen=True, slots=True)
class MeasurementPoint:
    timestamp: datetime
    value: float | None
    source_event_id: str

    def __post_init__(self) -> None:
        if not _is_utc(self.timestamp):
            raise ValueError("timestamp must be UTC")
        if self.value is not None and not isfinite(self.value):
            raise ValueError("measurement value must be finite or None")
        if not self.source_event_id:
            raise ValueError("source_event_id is required")


@dataclass(frozen=True, slots=True)
class SourceQuery:
    """Allowlisted, immutable provenance for a computed analytical value."""

    run_id: str
    station_id: str | None
    measurement_name: str | None
    filters: tuple[tuple[str, str], ...] = ()
    query_version: str = "analytics-query-v1"

    def __post_init__(self) -> None:
        if not self.run_id or not self.query_version:
            raise ValueError("run_id and query_version are required")
        if tuple(sorted(self.filters)) != self.filters:
            raise ValueError("source query filters must be sorted")
        if len({name for name, _ in self.filters}) != len(self.filters):
            raise ValueError("source query filter names must be unique")


DetectorParameter = str | int | float | bool


@dataclass(frozen=True, slots=True)
class DetectorConfig:
    """Canonical immutable configuration provenance for an anomaly method."""

    base_method_version: str
    parameters: tuple[tuple[str, DetectorParameter], ...]

    def __post_init__(self) -> None:
        if not self.base_method_version:
            raise ValueError("base_method_version is required")
        if not self.parameters or tuple(sorted(self.parameters, key=lambda item: item[0])) != self.parameters:
            raise ValueError("detector parameters must be nonempty and key-sorted")
        if len({name for name, _ in self.parameters}) != len(self.parameters):
            raise ValueError("detector parameter names must be unique")
        for name, value in self.parameters:
            if not name:
                raise ValueError("detector parameter names cannot be empty")
            if not isinstance(value, (str, int, float, bool)):
                raise ValueError("detector parameter values must be JSON scalars")
            if isinstance(value, float) and not isfinite(value):
                raise ValueError("detector numeric parameters must be finite")

    @property
    def canonical_json(self) -> str:
        return json.dumps(
            {
                "base_method_version": self.base_method_version,
                "parameters": dict(self.parameters),
            },
            allow_nan=False,
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        )

    @property
    def config_token(self) -> str:
        return sha256(self.canonical_json.encode("utf-8")).hexdigest()[:16]

    @property
    def method_version(self) -> str:
        return f"{self.base_method_version}+cfg-{self.config_token}"


@dataclass(frozen=True, slots=True)
class AnomalyRecord:
    signal_id: str
    run_id: str
    station_id: str | None
    signal_type: str
    measurement_name: str | None
    window_start: datetime
    window_end: datetime
    sample_size: int
    observed_value: float
    threshold_value: float
    method_version: str
    detector_config: DetectorConfig
    source_query: SourceQuery
    source_event_ids: tuple[str, ...]
    simulated: bool = field(default=True, init=False)

    def __post_init__(self) -> None:
        if not self.signal_id or not self.run_id or not self.signal_type:
            raise ValueError("signal identity is required")
        if not _is_utc(self.window_start) or not _is_utc(self.window_end):
            raise ValueError("anomaly window must be UTC")
        if self.window_start > self.window_end:
            raise ValueError("anomaly window is reversed")
        if self.sample_size < 1:
            raise ValueError("anomaly sample_size must be positive")
        if not isfinite(self.observed_value) or not isfinite(self.threshold_value):
            raise ValueError("anomaly values must be finite")
        if self.method_version != self.detector_config.method_version:
            raise ValueError("method_version must include the canonical detector config token")
        if self.source_query.run_id != self.run_id:
            raise ValueError("source query must belong to the anomaly run")
        if len(self.source_event_ids) != len(set(self.source_event_ids)):
            raise ValueError("source event IDs must be unique")
        if self.sample_size > len(self.source_event_ids):
            raise ValueError("sample_size cannot exceed preserved source-event provenance")


@dataclass(frozen=True, slots=True)
class AnalyticalEvidence:
    """Immutable/versioned operational evidence with explicit ownership."""

    evidence_id: str
    evidence_version: int
    run_id: str
    owner_type: Literal["standalone", "incident"]
    incident_id: str | None
    incident_version: int | None
    evidence_type: EvidenceType
    metric_key: str
    value: float | str | bool
    unit: str | None
    window_start: datetime
    window_end: datetime
    sample_size: int
    method_version: str
    query_hash: str
    source_event_ids: tuple[str, ...] = ()
    simulated: bool = field(default=True, init=False)

    def __post_init__(self) -> None:
        if not self.evidence_id or not self.run_id or not self.metric_key:
            raise ValueError("evidence identity is required")
        if self.evidence_version < 1:
            raise ValueError("evidence_version must be positive")
        if self.owner_type == "standalone":
            if self.incident_id is not None or self.incident_version is not None:
                raise ValueError("standalone evidence cannot name an incident")
        elif self.incident_id is None or self.incident_version is None:
            raise ValueError("incident evidence requires incident identity/version")
        elif self.incident_version < 1:
            raise ValueError("incident_version must be positive")
        if isinstance(self.value, float) and not isfinite(self.value):
            raise ValueError("evidence value must be finite")
        if not _is_utc(self.window_start) or not _is_utc(self.window_end):
            raise ValueError("evidence window must be UTC")
        if self.window_start > self.window_end:
            raise ValueError("evidence window is reversed")
        if self.sample_size < 0:
            raise ValueError("sample_size must be non-negative")
        if not self.method_version or not self.query_hash:
            raise ValueError("method_version and query_hash are required")
        if len(self.source_event_ids) != len(set(self.source_event_ids)):
            raise ValueError("source event IDs must be unique")


@dataclass(frozen=True, slots=True)
class CandidateEvidenceRef:
    """Candidate-specific ownership over immutable analytical evidence."""

    evidence: AnalyticalEvidence
    hypothesis: Hypothesis

    def __post_init__(self) -> None:
        if self.evidence.owner_type != "incident":
            raise ValueError("candidate evidence must be incident-owned")
        if self.hypothesis is Hypothesis.INSUFFICIENT_EVIDENCE:
            raise ValueError("insufficient-evidence sentinel cannot own evidence")
