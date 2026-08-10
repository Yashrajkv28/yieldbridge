"""Static local rendering from verified structured values only."""

from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256

from .models import (
    CandidateScoreClaim,
    ComponentValueClaim,
    EvidenceObservationClaim,
    IncidentBrief,
    PopulationComparisonClaim,
    ReasoningOutput,
    RenderedAnalysis,
    SafeActionCode,
    TemporalOrderClaim,
    VerifiedAnalysis,
)
from .verifier import verify_reasoning_output


HYPOTHESIS_LABELS = {
    "PKG_ALIGNMENT_DRIFT": "packaging alignment drift",
    "HANDLER_CONTACT_DEGRADATION": "handler contact degradation",
    "HANDLER_THERMAL_INSTABILITY": "handler thermal instability",
    "TESTER_CALIBRATION_OFFSET": "tester calibration offset",
    "UPSTREAM_LOT_QUALITY": "upstream lot quality",
    "INSUFFICIENT_EVIDENCE": "insufficient evidence",
}

ACTION_LABELS = {
    SafeActionCode.SIM_INSPECT_ALIGNMENT_TREND: "Inspect the simulated alignment trend",
    SafeActionCode.SIM_RECALIBRATE_AND_REPLAY: "Recalibrate the simulated process and replay",
    SafeActionCode.SIM_ISOLATE_SITE_AND_RETEST: "Isolate the simulated site and retest",
    SafeActionCode.SIM_RECORD_CONTACT_INSPECTION: "Record a simulated contact inspection",
    SafeActionCode.SIM_VERIFY_CHAMBER_CONTROL: "Verify simulated chamber control",
    SafeActionCode.SIM_VERIFY_SOAK_DURATION: "Verify simulated soak duration",
    SafeActionCode.SIM_COLLECT_MORE_EVIDENCE: "Collect more simulated evidence",
}


def _value_text(value: object, unit: str | None) -> str:
    value_text = f"{value:.6f}" if isinstance(value, float) else str(value).lower() if isinstance(value, bool) else str(value)
    return value_text if unit is None else f"{value_text} {unit}"


def render_verified_analysis(
    output: ReasoningOutput,
    brief: IncidentBrief,
    *,
    created_at: datetime | None = None,
) -> VerifiedAnalysis:
    """Verify again, then render only versioned local templates."""

    result = verify_reasoning_output(output, brief)
    if result.status != "passed" or result.output is None:
        raise ValueError("reasoning output did not pass local verification")
    output = result.output
    candidate_label = HYPOTHESIS_LABELS[output.leading_hypothesis.value]
    headline = f"Simulated analysis: {candidate_label} is {output.confidence_label.replace('_', ' ')}."
    sentences: list[str] = []
    for claim in output.claims:
        if isinstance(claim, CandidateScoreClaim):
            sentences.append(
                f"The stored {claim.score_version} score for {HYPOTHESIS_LABELS[claim.hypothesis.value]} is {claim.asserted_score:.4f}."
            )
        elif isinstance(claim, ComponentValueClaim):
            sentences.append(
                f"The stored {claim.component.value.replace('_', ' ')} component is {claim.asserted_value:.6f}."
            )
        elif isinstance(claim, (EvidenceObservationClaim, PopulationComparisonClaim, TemporalOrderClaim)):
            stored = brief.evidence_map()[claim.evidence_id]
            sentences.append(
                f"Stored aggregate evidence {stored.metric_key} is {_value_text(stored.value, stored.unit)}."
            )
    material = output.model_dump_json().encode("utf-8")
    # The stable identifier is content-derived and conforms to the durable
    # Stage 4 database contract (prefix plus 32 lowercase hexadecimal digits).
    analysis_id = "ana_" + sha256(material).hexdigest()[:32]
    render = RenderedAnalysis(
        headline=headline,
        claim_sentences=tuple(sentences),
        action_labels=tuple(ACTION_LABELS[item.action_code] for item in output.recommended_actions),
    )
    return VerifiedAnalysis(
        analysis_id=analysis_id,
        incident_id=output.incident_id,
        incident_version=output.incident_version,
        analysis_mode=output.analysis_mode,
        provider=output.provider,
        provider_model=output.provider_model,
        leading_hypothesis=output.leading_hypothesis,
        leading_score=output.leading_score,
        confidence_label=output.confidence_label,
        claims=output.claims,
        alternatives=output.alternatives,
        recommended_actions=output.recommended_actions,
        limitation_codes=output.limitation_codes,
        render=render,
        created_at=created_at or datetime.now(UTC),
    )
