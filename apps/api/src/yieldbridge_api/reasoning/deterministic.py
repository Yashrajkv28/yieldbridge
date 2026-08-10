"""Authoritative, provider-free structured reasoning adapter."""

from __future__ import annotations

from yieldbridge_api.analytics.models import EvidenceType, Hypothesis

from .models import (
    Alternative,
    CandidateScoreClaim,
    ComponentName,
    ComponentValueClaim,
    EvidenceObservationClaim,
    IncidentBrief,
    PopulationComparisonClaim,
    ReasoningOutput,
    RecommendedAction,
    SafeActionCode,
    TemporalOrderClaim,
)
from .verifier import ACTION_ALLOWLIST, COMPONENT_EVIDENCE_TYPE


HYPOTHESIS_ORDER = {hypothesis: index for index, hypothesis in enumerate(Hypothesis)}
COMPONENT_ORDER = tuple(ComponentName)


def _observation_claim(brief: IncidentBrief, hypothesis: Hypothesis, evidence_id: str):
    evidence = brief.evidence_map()[evidence_id]
    common = dict(
        hypothesis=hypothesis,
        evidence_id=evidence_id,
        evidence_value_path=evidence.value_path,
        asserted_value=evidence.value,
        unit=evidence.unit,
    )
    if evidence.evidence_type == EvidenceType.POPULATION:
        return PopulationComparisonClaim(**common)
    if evidence.evidence_type == EvidenceType.TEMPORAL:
        return TemporalOrderClaim(**common)
    return EvidenceObservationClaim(**common)


def deterministic_reasoning(
    brief: IncidentBrief,
    *,
    fallback: bool = False,
) -> ReasoningOutput:
    candidates = sorted(
        brief.candidates,
        key=lambda item: (-item.score, HYPOTHESIS_ORDER[item.hypothesis]),
    )
    leading = candidates[0]
    evidence_by_id = brief.evidence_map()

    component = next(
        (
            name
            for name in COMPONENT_ORDER
            if any(
                evidence_by_id[evidence_id].evidence_type == COMPONENT_EVIDENCE_TYPE[name]
                for evidence_id in leading.evidence_ids
            )
        ),
        ComponentName.DATA_QUALITY_SCORE,
    )
    compatible_ids = tuple(
        evidence_id
        for evidence_id in leading.evidence_ids
        if evidence_by_id[evidence_id].evidence_type == COMPONENT_EVIDENCE_TYPE[component]
    )
    if not compatible_ids:
        # IncidentBrief references are valid, but a provider-quality explanation
        # additionally requires typed component evidence.
        raise ValueError("leading candidate has no component-compatible evidence")
    observation_id = leading.evidence_ids[0]
    claims = (
        CandidateScoreClaim(
            hypothesis=leading.hypothesis,
            asserted_score=leading.score,
            evidence_ids=leading.evidence_ids,
        ),
        ComponentValueClaim(
            hypothesis=leading.hypothesis,
            component=component,
            asserted_value=leading.components.value_for(component),
            evidence_ids=compatible_ids,
        ),
        _observation_claim(brief, leading.hypothesis, observation_id),
    )
    alternatives = tuple(
        Alternative(
            hypothesis=candidate.hypothesis,
            score=candidate.score,
            evidence_ids=candidate.evidence_ids,
        )
        for candidate in candidates[1:5]
    )
    action = min(ACTION_ALLOWLIST[leading.hypothesis], key=lambda item: item.value)
    return ReasoningOutput(
        incident_id=brief.incident_id,
        incident_version=brief.incident_version,
        analysis_mode="deterministic_fallback" if fallback else "deterministic",
        provider="deterministic",
        provider_model=None,
        leading_hypothesis=leading.hypothesis,
        leading_score=leading.score,
        confidence_label=leading.confidence_label,
        claims=claims,
        alternatives=alternatives,
        recommended_actions=(
            RecommendedAction(
                action_code=action,
                hypothesis=leading.hypothesis,
                evidence_ids=(observation_id,),
            ),
        ),
        limitation_codes=brief.limitation_codes,
    )
