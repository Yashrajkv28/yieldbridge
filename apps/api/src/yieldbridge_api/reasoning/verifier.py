"""Fail-closed local verifier for provider reasoning attempts."""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN
from typing import Any

from pydantic import ValidationError

from yieldbridge_api.analytics.models import EvidenceType, Hypothesis

from .models import (
    CandidateScoreClaim,
    ComponentName,
    ComponentValueClaim,
    EvidenceObservationClaim,
    IncidentBrief,
    PopulationComparisonClaim,
    ReasoningOutput,
    SafeActionCode,
    TemporalOrderClaim,
    VerificationResult,
    contains_private_truth,
)


COMPONENT_EVIDENCE_TYPE = {
    ComponentName.TEMPORAL_PRECEDENCE: EvidenceType.TEMPORAL,
    ComponentName.AFFECTED_POPULATION_MATCH: EvidenceType.POPULATION,
    ComponentName.STATISTICAL_ASSOCIATION: EvidenceType.ASSOCIATION,
    ComponentName.FAULT_SIGNATURE_MATCH: EvidenceType.SIGNATURE,
    ComponentName.DATA_QUALITY_SCORE: EvidenceType.DATA_QUALITY,
}

ACTION_ALLOWLIST = {
    Hypothesis.PKG_ALIGNMENT_DRIFT: frozenset({
        SafeActionCode.SIM_INSPECT_ALIGNMENT_TREND,
        SafeActionCode.SIM_RECALIBRATE_AND_REPLAY,
    }),
    Hypothesis.HANDLER_CONTACT_DEGRADATION: frozenset({
        SafeActionCode.SIM_ISOLATE_SITE_AND_RETEST,
        SafeActionCode.SIM_RECORD_CONTACT_INSPECTION,
    }),
    Hypothesis.HANDLER_THERMAL_INSTABILITY: frozenset({
        SafeActionCode.SIM_VERIFY_CHAMBER_CONTROL,
        SafeActionCode.SIM_VERIFY_SOAK_DURATION,
    }),
    Hypothesis.TESTER_CALIBRATION_OFFSET: frozenset({
        SafeActionCode.SIM_COLLECT_MORE_EVIDENCE,
    }),
    Hypothesis.UPSTREAM_LOT_QUALITY: frozenset({
        SafeActionCode.SIM_COLLECT_MORE_EVIDENCE,
    }),
    Hypothesis.INSUFFICIENT_EVIDENCE: frozenset({
        SafeActionCode.SIM_COLLECT_MORE_EVIDENCE,
    }),
}


def parse_reasoning_output(raw: ReasoningOutput | dict[str, Any] | str | bytes) -> ReasoningOutput:
    if isinstance(raw, ReasoningOutput):
        return raw
    if isinstance(raw, (str, bytes)):
        return ReasoningOutput.model_validate_json(raw)
    # JSON round-trip makes this match the hosted JSON boundary and prevents
    # Python-object coercion from weakening the provider contract.
    return ReasoningOutput.model_validate_json(json.dumps(raw, ensure_ascii=True))


def _same_number(left: float, right: float) -> bool:
    try:
        quantum = Decimal("0.000001")
        return Decimal(str(left)).quantize(quantum, rounding=ROUND_HALF_EVEN) == Decimal(
            str(right)
        ).quantize(quantum, rounding=ROUND_HALF_EVEN)
    except (InvalidOperation, ValueError):
        return False


def _same_scalar(asserted: object, stored: object) -> bool:
    if isinstance(stored, bool) or isinstance(asserted, bool):
        return type(asserted) is type(stored) and asserted == stored
    if isinstance(stored, (int, float)) and isinstance(asserted, (int, float)):
        return _same_number(float(asserted), float(stored))
    return type(asserted) is type(stored) and asserted == stored


def verify_reasoning_output(
    raw: ReasoningOutput | dict[str, Any] | str | bytes,
    brief: IncidentBrief,
) -> VerificationResult:
    reasons: set[str] = set()
    try:
        output = parse_reasoning_output(raw)
    except (ValidationError, ValueError, TypeError, json.JSONDecodeError):
        return VerificationResult(status="rejected", reason_codes=("schema_invalid",))

    if contains_private_truth(output.model_dump(mode="json")):
        reasons.add("forbidden_truth_token")
    if (output.incident_id, output.incident_version) != (
        brief.incident_id,
        brief.incident_version,
    ):
        reasons.add("incident_mismatch")

    candidates = brief.candidate_map()
    evidence = brief.evidence_map()
    leading = candidates.get(output.leading_hypothesis)
    if leading is None:
        reasons.add("unknown_hypothesis")
    else:
        if not _same_number(output.leading_score, leading.score):
            reasons.add("leading_score_mismatch")
        if output.confidence_label != leading.confidence_label:
            reasons.add("confidence_mismatch")
        authoritative_leading = min(
            brief.candidates,
            key=lambda item: (-item.score, tuple(Hypothesis).index(item.hypothesis)),
        )
        if leading.hypothesis != authoritative_leading.hypothesis:
            reasons.add("leading_candidate_mismatch")
    if set(output.limitation_codes) != set(brief.limitation_codes):
        reasons.add("limitation_mismatch")

    alternative_hypotheses: set[Hypothesis] = set()
    for alternative in output.alternatives:
        candidate = candidates.get(alternative.hypothesis)
        if alternative.hypothesis == output.leading_hypothesis:
            reasons.add("alternative_duplicates_leading")
        if alternative.hypothesis in alternative_hypotheses:
            reasons.add("duplicate_alternative")
        alternative_hypotheses.add(alternative.hypothesis)
        if candidate is None:
            reasons.add("unknown_hypothesis")
            continue
        if not _same_number(alternative.score, candidate.score):
            reasons.add("alternative_score_mismatch")
        if alternative.score > output.leading_score:
            reasons.add("alternative_above_leading")
        if not set(alternative.evidence_ids).issubset(candidate.evidence_ids):
            reasons.add("evidence_owner_mismatch")

    leading_score_claims = 0
    leading_component_claims = 0
    leading_evidence_claims = 0
    for claim in output.claims:
        candidate = candidates.get(claim.hypothesis)
        if candidate is None:
            reasons.add("unknown_hypothesis")
            continue

        if isinstance(claim, CandidateScoreClaim):
            if claim.hypothesis == output.leading_hypothesis:
                leading_score_claims += 1
            if claim.score_version != candidate.score_version or not _same_number(
                claim.asserted_score, candidate.score
            ):
                reasons.add("candidate_score_mismatch")
            if not set(claim.evidence_ids).issubset(candidate.evidence_ids):
                reasons.add("evidence_owner_mismatch")
        elif isinstance(claim, ComponentValueClaim):
            if claim.hypothesis == output.leading_hypothesis:
                leading_component_claims += 1
            if not _same_number(claim.asserted_value, candidate.components.value_for(claim.component)):
                reasons.add("component_value_mismatch")
            owned = set(candidate.evidence_ids)
            if not set(claim.evidence_ids).issubset(owned):
                reasons.add("evidence_owner_mismatch")
            required_type = COMPONENT_EVIDENCE_TYPE[claim.component]
            if not any(
                evidence.get(evidence_id) is not None
                and evidence[evidence_id].evidence_type == required_type
                for evidence_id in claim.evidence_ids
            ):
                reasons.add("component_evidence_type_mismatch")
        else:
            if claim.hypothesis == output.leading_hypothesis:
                leading_evidence_claims += 1
            stored = evidence.get(claim.evidence_id)
            if stored is None:
                reasons.add("unknown_evidence")
                continue
            if claim.evidence_id not in candidate.evidence_ids:
                reasons.add("evidence_owner_mismatch")
            if (stored.incident_id, stored.incident_version) != (
                brief.incident_id,
                brief.incident_version,
            ):
                reasons.add("evidence_version_mismatch")
            if isinstance(claim, PopulationComparisonClaim) and stored.evidence_type != EvidenceType.POPULATION:
                reasons.add("evidence_type_mismatch")
            if isinstance(claim, TemporalOrderClaim) and stored.evidence_type != EvidenceType.TEMPORAL:
                reasons.add("evidence_type_mismatch")
            if not isinstance(
                claim,
                (EvidenceObservationClaim, PopulationComparisonClaim, TemporalOrderClaim),
            ):
                reasons.add("claim_type_invalid")
            if claim.evidence_value_path != stored.value_path:
                reasons.add("evidence_path_mismatch")
            if not _same_scalar(claim.asserted_value, stored.value):
                reasons.add("evidence_value_mismatch")
            if claim.unit != stored.unit:
                reasons.add("evidence_unit_mismatch")

    if leading_score_claims != 1 or leading_component_claims < 1 or leading_evidence_claims < 1:
        reasons.add("missing_leading_claim_coverage")

    for action in output.recommended_actions:
        candidate = candidates.get(action.hypothesis)
        if candidate is None:
            reasons.add("unknown_hypothesis")
            continue
        if action.action_code not in ACTION_ALLOWLIST[action.hypothesis]:
            reasons.add("forbidden_action")
        if not set(action.evidence_ids).issubset(candidate.evidence_ids):
            reasons.add("evidence_owner_mismatch")

    if reasons:
        return VerificationResult(status="rejected", reason_codes=tuple(sorted(reasons)))
    return VerificationResult(status="passed", output=output)
