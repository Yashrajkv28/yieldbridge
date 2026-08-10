from __future__ import annotations

import inspect
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta

import pytest

from yieldbridge_api.analytics import (
    AnalyticalEvidence,
    AnomalyRecord,
    CandidateEvidenceRef,
    DetectorConfig,
    EvidenceType,
    Hypothesis,
    IncidentGroup,
    SourceQuery,
    TemporalRelation,
    confidence_label,
    correlation_association,
    data_quality_component,
    fault_signature_component,
    population_jaccard,
    regroup_incidents,
    score_candidate,
    site_gap_association,
    sort_candidates,
    temporal_component,
)
from yieldbridge_api.analytics.candidates import COMPONENT_WEIGHTS


START = datetime(2026, 8, 6, tzinfo=UTC)


def _signal(signal_id: str, run_id: str, start: int, end: int) -> AnomalyRecord:
    detector_config = DetectorConfig("fixture-v1", (("threshold", 5.0),))
    return AnomalyRecord(
        signal_id=signal_id,
        run_id=run_id,
        station_id="TST-01",
        signal_type="fixture",
        measurement_name="chamber_temperature_c",
        window_start=START + timedelta(seconds=start),
        window_end=START + timedelta(seconds=end),
        sample_size=1,
        observed_value=6.0,
        threshold_value=5.0,
        method_version=detector_config.method_version,
        detector_config=detector_config,
        source_query=SourceQuery(run_id, "TST-01", "chamber_temperature_c"),
        source_event_ids=(f"evt_{signal_id}",),
    )


def test_same_run_incident_grouping_uses_overlap_and_max_transit_transitively() -> None:
    signals = (
        _signal("ana_A", "run_1", 0, 5),
        _signal("ana_B", "run_1", 7, 8),
        _signal("ana_C", "run_1", 10, 11),
        _signal("ana_D", "run_1", 20, 21),
    )
    groups = regroup_incidents(signals, max_transit=timedelta(seconds=2))
    assert len(groups) == 2
    assert groups[0].signal_ids == ("ana_A", "ana_B", "ana_C")
    assert groups[0].version == 1
    assert groups[1].signal_ids == ("ana_D",)


def test_incident_grouping_never_crosses_run_boundary() -> None:
    groups = regroup_incidents(
        (_signal("ana_A", "run_1", 0, 5), _signal("ana_B", "run_2", 0, 5)),
        max_transit=timedelta(hours=1),
    )
    assert len(groups) == 2
    assert {group.run_id for group in groups} == {"run_1", "run_2"}


def test_incident_version_preserves_unchanged_and_increments_once_on_regroup() -> None:
    first_signal = _signal("ana_A", "run_1", 0, 5)
    original = regroup_incidents((first_signal,), max_transit=timedelta(seconds=2))[0]
    unchanged = regroup_incidents(
        (first_signal,), max_transit=timedelta(seconds=2), existing=(original,)
    )[0]
    assert unchanged.incident_id == original.incident_id
    assert unchanged.version == 1

    expanded = regroup_incidents(
        (first_signal, _signal("ana_B", "run_1", 6, 7)),
        max_transit=timedelta(seconds=2),
        existing=(original,),
    )[0]
    assert expanded.incident_id == original.incident_id
    assert expanded.version == 2


def test_incident_merge_keeps_stable_id_and_increments_from_highest_version() -> None:
    left = IncidentGroup("inc_A", "run_1", 2, START, START + timedelta(seconds=2), ("ana_A",))
    right = IncidentGroup(
        "inc_B", "run_1", 4, START + timedelta(seconds=8), START + timedelta(seconds=10), ("ana_B",)
    )
    merged = regroup_incidents(
        (
            _signal("ana_A", "run_1", 0, 2),
            _signal("ana_M", "run_1", 4, 6),
            _signal("ana_B", "run_1", 8, 10),
        ),
        max_transit=timedelta(seconds=2),
        existing=(left, right),
    )[0]
    assert merged.incident_id == "inc_A"
    assert merged.version == 5


def test_bridge_removal_retains_existing_identity_for_only_one_successor() -> None:
    left = _signal("ana_A", "run_1", 0, 2)
    bridge = _signal("ana_M", "run_1", 4, 6)
    right = _signal("ana_B", "run_1", 8, 10)
    original = regroup_incidents(
        (left, bridge, right), max_transit=timedelta(seconds=2)
    )[0]

    split = regroup_incidents(
        (left, right),
        max_transit=timedelta(seconds=2),
        existing=(original,),
    )
    repeated = regroup_incidents(
        (left, right),
        max_transit=timedelta(seconds=2),
        existing=(original,),
    )

    assert len(split) == 2
    assert len({item.incident_id for item in split}) == 2
    assert split[0].incident_id == original.incident_id
    assert split[0].version == original.version + 1
    assert split[1].incident_id != original.incident_id
    assert split[1].version == 1
    assert split == repeated


def test_candidate_component_formulas_have_hand_computed_values() -> None:
    assert temporal_component(TemporalRelation.PRECEDES_WITHIN_MAX_LAG) == 1.0
    assert temporal_component(TemporalRelation.OVERLAPPING_PLAUSIBLE) == 0.7
    assert population_jaccard({"site:3", "lot:1"}, {"site:3", "lot:2"}) == pytest.approx(1 / 3)
    assert correlation_association(0.30, 15) == pytest.approx(0.25)
    assert site_gap_association(0.125, 20, 40) == pytest.approx(0.5)
    assert fault_signature_component([True, False, None, 0.5]) == pytest.approx(0.375)
    assert data_quality_component(
        completeness=0.9,
        integrity=0.8,
        sample_size=15,
        sequence_continuity=1.0,
    ) == pytest.approx(0.8)


def test_candidate_component_missing_minimums_return_insufficient_inputs() -> None:
    assert temporal_component(None) is None
    assert population_jaccard({"site:3"}, set()) is None
    assert correlation_association(0.5, 2) is None
    assert site_gap_association(0.5, 19, 40) is None
    assert fault_signature_component([]) is None
    assert data_quality_component(
        completeness=None, integrity=1.0, sample_size=30, sequence_continuity=1.0
    ) is None


def _evidence_refs(hypothesis: Hypothesis) -> tuple[CandidateEvidenceRef, ...]:
    return tuple(
        CandidateEvidenceRef(
            AnalyticalEvidence(
                evidence_id=f"evi_{evidence_type.value}",
                evidence_version=1,
                run_id="run_1",
                owner_type="incident",
                incident_id="inc_1",
                incident_version=3,
                evidence_type=evidence_type,
                metric_key=f"fixture.{evidence_type.value}",
                value=1.0,
                unit="ratio",
                window_start=START,
                window_end=START + timedelta(minutes=1),
                sample_size=30,
                method_version="fixture-v1",
                query_hash=f"hash-{evidence_type.value}",
            ),
            hypothesis,
        )
        for evidence_type in EvidenceType
    )


def test_candidate_score_weighted_fixture_confidence_and_evidence_ownership() -> None:
    candidate = score_candidate(
        Hypothesis.PKG_ALIGNMENT_DRIFT,
        temporal_precedence=1.0,
        affected_population_match=0.8,
        statistical_association=0.5,
        fault_signature_match=0.5,
        data_quality_score=0.75,
        evidence=_evidence_refs(Hypothesis.PKG_ALIGNMENT_DRIFT),
    )
    assert candidate.hypothesis is Hypothesis.PKG_ALIGNMENT_DRIFT
    assert candidate.score == 0.75
    assert candidate.score_version == "candidate-score-v1"
    assert candidate.confidence_label == "strongly_supported"
    assert len(candidate.evidence_ids) == 5


def test_missing_component_or_candidate_owned_evidence_returns_sentinel_not_partial_score() -> None:
    refs = _evidence_refs(Hypothesis.HANDLER_CONTACT_DEGRADATION)
    missing_component = score_candidate(
        Hypothesis.HANDLER_CONTACT_DEGRADATION,
        temporal_precedence=1.0,
        affected_population_match=1.0,
        statistical_association=None,
        fault_signature_match=1.0,
        data_quality_score=1.0,
        evidence=refs,
    )
    missing_evidence_type = score_candidate(
        Hypothesis.HANDLER_CONTACT_DEGRADATION,
        temporal_precedence=1.0,
        affected_population_match=1.0,
        statistical_association=1.0,
        fault_signature_match=1.0,
        data_quality_score=1.0,
        evidence=refs[:-1],
    )
    for candidate in (missing_component, missing_evidence_type):
        assert candidate.hypothesis is Hypothesis.INSUFFICIENT_EVIDENCE
        assert candidate.score == 0.0
        assert candidate.evidence_ids == ()


def test_wrong_candidate_evidence_owner_fails_closed() -> None:
    result = score_candidate(
        Hypothesis.HANDLER_THERMAL_INSTABILITY,
        temporal_precedence=1.0,
        affected_population_match=1.0,
        statistical_association=1.0,
        fault_signature_match=1.0,
        data_quality_score=1.0,
        evidence=_evidence_refs(Hypothesis.PKG_ALIGNMENT_DRIFT),
    )
    assert result.hypothesis is Hypothesis.INSUFFICIENT_EVIDENCE


def test_confidence_boundaries_and_deterministic_tie_sort() -> None:
    assert confidence_label(0.75) == "strongly_supported"
    assert confidence_label(0.50) == "possible"
    assert confidence_label(0.4999) == "insufficient_evidence"
    alignment = score_candidate(
        Hypothesis.PKG_ALIGNMENT_DRIFT,
        temporal_precedence=0.5,
        affected_population_match=0.5,
        statistical_association=0.5,
        fault_signature_match=0.5,
        data_quality_score=0.5,
        evidence=_evidence_refs(Hypothesis.PKG_ALIGNMENT_DRIFT),
    )
    thermal = score_candidate(
        Hypothesis.HANDLER_THERMAL_INSTABILITY,
        temporal_precedence=0.5,
        affected_population_match=0.5,
        statistical_association=0.5,
        fault_signature_match=0.5,
        data_quality_score=0.5,
        evidence=_evidence_refs(Hypothesis.HANDLER_THERMAL_INSTABILITY),
    )
    assert tuple(item.hypothesis for item in sort_candidates((thermal, alignment))) == (
        Hypothesis.PKG_ALIGNMENT_DRIFT,
        Hypothesis.HANDLER_THERMAL_INSTABILITY,
    )


def test_candidate_weights_are_frozen_and_sum_to_one() -> None:
    assert sum(COMPONENT_WEIGHTS.values()) == pytest.approx(1.0)
    with pytest.raises(TypeError):
        COMPONENT_WEIGHTS["temporal_precedence"] = 0.5  # type: ignore[index]


def test_evidence_is_immutable_versioned_and_owner_validated() -> None:
    evidence = _evidence_refs(Hypothesis.PKG_ALIGNMENT_DRIFT)[0].evidence
    assert evidence.evidence_version == 1
    assert evidence.incident_version == 3
    with pytest.raises(FrozenInstanceError):
        evidence.sample_size = 99  # type: ignore[misc]
    with pytest.raises(ValueError):
        AnalyticalEvidence(
            "evi_bad",
            1,
            "run_1",
            "standalone",
            "inc_forbidden",
            1,
            EvidenceType.TEMPORAL,
            "metric",
            1.0,
            None,
            START,
            START,
            1,
            "v1",
            "hash",
        )


def test_scoring_api_has_no_ground_truth_or_scenario_input() -> None:
    parameter_names = set(inspect.signature(score_candidate).parameters)
    assert not parameter_names.intersection(
        {"scenario", "true_cause", "formula_id", "fault_start_ordinal", "ground_truth"}
    )
