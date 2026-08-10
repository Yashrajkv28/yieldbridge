from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from yieldbridge_api.analytics.models import EvidenceType, Hypothesis
from yieldbridge_api.reasoning import (
    CandidateBrief,
    CandidateComponentsBrief,
    EvidenceBrief,
    IncidentBrief,
    deterministic_reasoning,
    render_verified_analysis,
    verify_reasoning_output,
)


def _components(base: float = 0.8) -> CandidateComponentsBrief:
    return CandidateComponentsBrief(
        temporal_precedence=base,
        affected_population_match=base - 0.05,
        statistical_association=base - 0.1,
        fault_signature_match=base - 0.15,
        data_quality_score=base - 0.2,
    )


def incident_brief() -> IncidentBrief:
    evidence_types = tuple(EvidenceType)
    evidence = tuple(
        EvidenceBrief(
            evidence_id=f"ev_a_{index}",
            evidence_version=1,
            incident_id="inc_01",
            incident_version=3,
            evidence_type=evidence_type,
            metric_key=f"aggregate.metric.{evidence_type.value}",
            value_path="/value",
            value=round(0.61 + index * 0.01, 6),
            unit="ratio",
            sample_size=40,
            method_version="analytics-v1",
        )
        for index, evidence_type in enumerate(evidence_types)
    ) + tuple(
        EvidenceBrief(
            evidence_id=f"ev_b_{index}",
            evidence_version=1,
            incident_id="inc_01",
            incident_version=3,
            evidence_type=evidence_type,
            metric_key=f"aggregate.alternative.{evidence_type.value}",
            value_path="/value",
            value=round(0.41 + index * 0.01, 6),
            unit="ratio",
            sample_size=40,
            method_version="analytics-v1",
        )
        for index, evidence_type in enumerate(evidence_types)
    )
    return IncidentBrief(
        incident_id="inc_01",
        incident_version=3,
        candidates=(
            CandidateBrief(
                hypothesis=Hypothesis.PKG_ALIGNMENT_DRIFT,
                score=0.81,
                confidence_label="strongly_supported",
                components=_components(),
                evidence_ids=tuple(f"ev_a_{index}" for index in range(5)),
            ),
            CandidateBrief(
                hypothesis=Hypothesis.HANDLER_CONTACT_DEGRADATION,
                score=0.61,
                confidence_label="possible",
                components=_components(0.7),
                evidence_ids=tuple(f"ev_b_{index}" for index in range(5)),
            ),
        ),
        evidence=evidence,
        limitation_codes=("SIMULATED_ONLY",),
    )


def _dump() -> dict[str, object]:
    return deterministic_reasoning(incident_brief()).model_dump(mode="json")


def test_deterministic_output_passes_exact_contract_and_local_rendering() -> None:
    brief = incident_brief()
    output = deterministic_reasoning(brief)
    result = verify_reasoning_output(output, brief)
    verified = render_verified_analysis(output, brief)

    assert result.status == "passed"
    assert output.schema_version == "reasoning-output-v2"
    assert output.analysis_mode == "deterministic"
    assert output.provider == "deterministic"
    assert output.provider_model is None
    assert output.verification_status == "pending"
    assert verified.verification_status == "passed"
    assert verified.render.template_version == "reasoning-render-v1"
    assert "Simulated analysis" in verified.render.headline


def test_output_contract_is_closed_and_provider_free_prose_is_rejected() -> None:
    raw = _dump()
    raw["summary"] = "provider prose must never be accepted"
    result = verify_reasoning_output(raw, incident_brief())
    assert result.reason_codes == ("schema_invalid",)

    raw = _dump()
    raw["leading_score"] = "0.81"
    assert verify_reasoning_output(raw, incident_brief()).reason_codes == ("schema_invalid",)


def test_invented_and_cross_owner_evidence_are_rejected() -> None:
    raw = _dump()
    raw["claims"][0]["evidence_ids"] = ["invented"]  # type: ignore[index]
    assert "evidence_owner_mismatch" in verify_reasoning_output(raw, incident_brief()).reason_codes

    raw = _dump()
    raw["claims"][0]["evidence_ids"] = ["ev_b_0"]  # type: ignore[index]
    assert "evidence_owner_mismatch" in verify_reasoning_output(raw, incident_brief()).reason_codes


def test_candidate_and_component_value_mismatch_are_rejected() -> None:
    raw = _dump()
    raw["claims"][0]["asserted_score"] = 0.80  # type: ignore[index]
    assert "candidate_score_mismatch" in verify_reasoning_output(raw, incident_brief()).reason_codes

    raw = _dump()
    raw["claims"][1]["asserted_value"] = 0.79  # type: ignore[index]
    assert "component_value_mismatch" in verify_reasoning_output(raw, incident_brief()).reason_codes


def test_wrong_evidence_type_value_unit_and_path_are_rejected() -> None:
    raw = _dump()
    # Deterministic first observation is temporal. Claiming population is incompatible.
    raw["claims"][2]["claim_type"] = "population_comparison"  # type: ignore[index]
    assert "evidence_type_mismatch" in verify_reasoning_output(raw, incident_brief()).reason_codes

    raw = _dump()
    raw["claims"][2]["asserted_value"] = 0.99  # type: ignore[index]
    assert "evidence_value_mismatch" in verify_reasoning_output(raw, incident_brief()).reason_codes

    raw = _dump()
    raw["claims"][2]["unit"] = "percent"  # type: ignore[index]
    assert "evidence_unit_mismatch" in verify_reasoning_output(raw, incident_brief()).reason_codes

    raw = _dump()
    raw["claims"][2]["evidence_value_path"] = "/other"  # type: ignore[index]
    assert verify_reasoning_output(raw, incident_brief()).reason_codes == ("schema_invalid",)


def test_cross_version_evidence_is_rejected_at_brief_boundary() -> None:
    raw = incident_brief().model_dump(mode="json")
    raw["evidence"][0]["incident_version"] = 2  # type: ignore[index]
    with pytest.raises(ValidationError, match="current incident version"):
        IncidentBrief.model_validate_json(json.dumps(raw))


def test_forbidden_action_and_contradictory_action_hypothesis_are_rejected() -> None:
    raw = _dump()
    raw["recommended_actions"][0]["action_code"] = "SIM_VERIFY_CHAMBER_CONTROL"  # type: ignore[index]
    assert "forbidden_action" in verify_reasoning_output(raw, incident_brief()).reason_codes

    raw = _dump()
    raw["recommended_actions"][0]["hypothesis"] = "HANDLER_CONTACT_DEGRADATION"  # type: ignore[index]
    reasons = verify_reasoning_output(raw, incident_brief()).reason_codes
    assert "forbidden_action" in reasons or "evidence_owner_mismatch" in reasons


@pytest.mark.parametrize("remove_index", [0, 1, 2])
def test_missing_leading_claim_coverage_is_rejected(remove_index: int) -> None:
    raw = _dump()
    raw["claims"].pop(remove_index)  # type: ignore[union-attr]
    assert "missing_leading_claim_coverage" in verify_reasoning_output(raw, incident_brief()).reason_codes


def test_forbidden_truth_tokens_are_rejected_from_brief_and_output() -> None:
    raw = incident_brief().model_dump(mode="json")
    raw["evidence"][0]["metric_key"] = "formula_id"  # type: ignore[index]
    with pytest.raises(ValidationError, match="private truth token"):
        IncidentBrief.model_validate_json(json.dumps(raw))

    raw_output = _dump()
    raw_output["incident_id"] = "handler_site3_contact_degradation"
    assert verify_reasoning_output(raw_output, incident_brief()).reason_codes == ("schema_invalid",)


def test_brief_is_aggregate_only_and_has_no_raw_or_private_fields() -> None:
    payload = json.loads(incident_brief().model_dump_json())
    serialized = json.dumps(payload).casefold()
    for forbidden in (
        "telemetry", "raw_event", "source_event", "scenario", "true_cause",
        "fault_start", "formula_id", "ground_truth", "contact_false_reject",
    ):
        assert forbidden not in serialized


def test_confidence_and_alternative_must_equal_authoritative_candidates() -> None:
    raw = _dump()
    raw["confidence_label"] = "possible"
    assert "confidence_mismatch" in verify_reasoning_output(raw, incident_brief()).reason_codes

    raw = _dump()
    raw["alternatives"][0]["score"] = 0.62  # type: ignore[index]
    assert "alternative_score_mismatch" in verify_reasoning_output(raw, incident_brief()).reason_codes


def test_limitations_are_authoritative_and_always_mark_simulation() -> None:
    raw_brief = incident_brief().model_dump(mode="json")
    raw_brief["limitation_codes"] = ["DATA_QUALITY_LIMITED"]
    with pytest.raises(ValidationError, match="SIMULATED_ONLY"):
        IncidentBrief.model_validate_json(json.dumps(raw_brief))

    raw_output = _dump()
    raw_output["limitation_codes"] = ["SIMULATED_ONLY", "DATA_QUALITY_LIMITED"]
    assert "limitation_mismatch" in verify_reasoning_output(
        raw_output, incident_brief()
    ).reason_codes
