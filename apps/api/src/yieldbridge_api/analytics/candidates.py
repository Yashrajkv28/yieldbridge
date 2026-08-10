"""Candidate-score-v1 components and deterministic ranking.

Inputs intentionally contain no selected scenario, ground truth, private formula,
or fault schedule.  Scores are hypotheses over operational evidence only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from math import isfinite
from statistics import fmean
from types import MappingProxyType
from typing import Iterable, Sequence

from .models import CandidateEvidenceRef, EvidenceType, Hypothesis


SCORE_VERSION = "candidate-score-v1"
COMPONENT_WEIGHTS = MappingProxyType({
    "temporal_precedence": 0.30,
    "affected_population_match": 0.25,
    "statistical_association": 0.20,
    "fault_signature_match": 0.15,
    "data_quality_score": 0.10,
})
HYPOTHESIS_ORDER = {hypothesis: index for index, hypothesis in enumerate(Hypothesis)}


class TemporalRelation(StrEnum):
    PRECEDES_WITHIN_MAX_LAG = "precedes_within_max_lag"
    OVERLAPPING_PLAUSIBLE = "overlapping_plausible"
    INDETERMINATE = "indeterminate"
    AFTER = "after"


TEMPORAL_VALUES = {
    TemporalRelation.PRECEDES_WITHIN_MAX_LAG: 1.0,
    TemporalRelation.OVERLAPPING_PLAUSIBLE: 0.7,
    TemporalRelation.INDETERMINATE: 0.3,
    TemporalRelation.AFTER: 0.0,
}


@dataclass(frozen=True, slots=True)
class CandidateComponents:
    temporal_precedence: float
    affected_population_match: float
    statistical_association: float
    fault_signature_match: float
    data_quality_score: float

    def __post_init__(self) -> None:
        for value in self.as_tuple():
            if not isfinite(value) or not 0 <= value <= 1:
                raise ValueError("candidate components must be finite in [0,1]")

    def as_tuple(self) -> tuple[float, ...]:
        return (
            self.temporal_precedence,
            self.affected_population_match,
            self.statistical_association,
            self.fault_signature_match,
            self.data_quality_score,
        )


ZERO_COMPONENTS = CandidateComponents(0.0, 0.0, 0.0, 0.0, 0.0)


@dataclass(frozen=True, slots=True)
class CandidateScore:
    hypothesis: Hypothesis
    score: float
    confidence_label: str
    components: CandidateComponents
    evidence_ids: tuple[str, ...]
    score_version: str = field(default=SCORE_VERSION, init=False)

    def __post_init__(self) -> None:
        if not isfinite(self.score) or not 0 <= self.score <= 1:
            raise ValueError("candidate score must be finite in [0,1]")
        if self.confidence_label not in {
            "strongly_supported",
            "possible",
            "insufficient_evidence",
        }:
            raise ValueError("unknown confidence label")
        if len(self.evidence_ids) != len(set(self.evidence_ids)):
            raise ValueError("candidate evidence IDs must be unique")
        if tuple(sorted(self.evidence_ids)) != self.evidence_ids:
            raise ValueError("candidate evidence IDs must be sorted")


def temporal_component(relation: TemporalRelation | None) -> float | None:
    return None if relation is None else TEMPORAL_VALUES[relation]


def population_jaccard(observed: Iterable[str], expected_signature: Iterable[str]) -> float | None:
    observed_set = frozenset(observed)
    expected_set = frozenset(expected_signature)
    if not expected_set:
        return None
    return len(observed_set & expected_set) / len(observed_set | expected_set)


def correlation_association(spearman_rho: float | None, sample_size: int) -> float | None:
    if sample_size < 0:
        raise ValueError("sample_size must be non-negative")
    if spearman_rho is None or sample_size < 3:
        return None
    if not isfinite(spearman_rho) or not -1 <= spearman_rho <= 1:
        raise ValueError("Spearman rho must be finite in [-1,1]")
    return min(1.0, abs(spearman_rho) / 0.60) * min(1.0, sample_size / 30)


def site_gap_association(
    absolute_yield_gap: float | None,
    candidate_sample_size: int,
    comparison_sample_size: int,
) -> float | None:
    if candidate_sample_size < 0 or comparison_sample_size < 0:
        raise ValueError("sample sizes must be non-negative")
    if absolute_yield_gap is None or candidate_sample_size < 20 or comparison_sample_size < 40:
        return None
    if not isfinite(absolute_yield_gap) or not 0 <= absolute_yield_gap <= 1:
        raise ValueError("absolute_yield_gap must be finite in [0,1]")
    return min(1.0, absolute_yield_gap / 0.25)


def fault_signature_component(checks: Sequence[float | bool | None]) -> float | None:
    if not checks:
        return None
    values: list[float] = []
    for check in checks:
        if check is None:
            values.append(0.0)
        elif isinstance(check, bool):
            values.append(float(check))
        elif not isfinite(check) or not 0 <= check <= 1:
            raise ValueError("signature checks must be in [0,1], bool, or None")
        else:
            values.append(float(check))
    return fmean(values)


def data_quality_component(
    *,
    completeness: float | None,
    integrity: float | None,
    sample_size: int,
    sequence_continuity: float | None,
) -> float | None:
    if sample_size < 0:
        raise ValueError("sample_size must be non-negative")
    if completeness is None or integrity is None or sequence_continuity is None:
        return None
    values = (completeness, integrity, sequence_continuity)
    if any(not isfinite(value) or not 0 <= value <= 1 for value in values):
        raise ValueError("data-quality inputs must be finite in [0,1]")
    return (
        0.40 * completeness
        + 0.30 * integrity
        + 0.20 * min(1.0, sample_size / 30)
        + 0.10 * sequence_continuity
    )


def confidence_label(score: float) -> str:
    if not isfinite(score) or not 0 <= score <= 1:
        raise ValueError("score must be finite in [0,1]")
    if score >= 0.75:
        return "strongly_supported"
    if score >= 0.50:
        return "possible"
    return "insufficient_evidence"


def _evidence_is_complete(
    hypothesis: Hypothesis,
    evidence: Sequence[CandidateEvidenceRef],
) -> bool:
    if not evidence:
        return False
    if any(item.hypothesis is not hypothesis for item in evidence):
        return False
    incident_owners = {
        (item.evidence.run_id, item.evidence.incident_id, item.evidence.incident_version)
        for item in evidence
    }
    if len(incident_owners) != 1:
        return False
    evidence_ids = [item.evidence.evidence_id for item in evidence]
    if len(evidence_ids) != len(set(evidence_ids)):
        return False
    return {item.evidence.evidence_type for item in evidence} == set(EvidenceType)


def score_candidate(
    hypothesis: Hypothesis,
    *,
    temporal_precedence: float | None,
    affected_population_match: float | None,
    statistical_association: float | None,
    fault_signature_match: float | None,
    data_quality_score: float | None,
    evidence: Sequence[CandidateEvidenceRef],
) -> CandidateScore:
    if hypothesis is Hypothesis.INSUFFICIENT_EVIDENCE:
        raise ValueError("score a concrete analytical hypothesis")
    component_values = (
        temporal_precedence,
        affected_population_match,
        statistical_association,
        fault_signature_match,
        data_quality_score,
    )
    if any(value is None for value in component_values) or not _evidence_is_complete(hypothesis, evidence):
        return CandidateScore(
            hypothesis=Hypothesis.INSUFFICIENT_EVIDENCE,
            score=0.0,
            confidence_label="insufficient_evidence",
            components=ZERO_COMPONENTS,
            evidence_ids=(),
        )
    components = CandidateComponents(*(float(value) for value in component_values))
    score = round(
        COMPONENT_WEIGHTS["temporal_precedence"] * components.temporal_precedence
        + COMPONENT_WEIGHTS["affected_population_match"] * components.affected_population_match
        + COMPONENT_WEIGHTS["statistical_association"] * components.statistical_association
        + COMPONENT_WEIGHTS["fault_signature_match"] * components.fault_signature_match
        + COMPONENT_WEIGHTS["data_quality_score"] * components.data_quality_score,
        4,
    )
    return CandidateScore(
        hypothesis=hypothesis,
        score=score,
        confidence_label=confidence_label(score),
        components=components,
        evidence_ids=tuple(sorted(item.evidence.evidence_id for item in evidence)),
    )


def sort_candidates(candidates: Iterable[CandidateScore]) -> tuple[CandidateScore, ...]:
    return tuple(
        sorted(
            candidates,
            key=lambda candidate: (-candidate.score, HYPOTHESIS_ORDER[candidate.hypothesis]),
        )
    )
