"""Closed, provider-neutral Stage 4 reasoning contracts.

Only validated aggregate operational evidence belongs in :class:`IncidentBrief`.
The models intentionally have no telemetry, database, simulator-configuration,
tool, or executable-code fields.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from math import isfinite
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_serializer,
    field_validator,
    model_validator,
)

from yieldbridge_api.analytics.models import EvidenceType, Hypothesis


Identifier = Annotated[str, StringConstraints(min_length=1, max_length=160)]
ValuePath = Literal["/value"]
Scalar = float | str | bool
ConfidenceLabel = Literal["strongly_supported", "possible", "insufficient_evidence"]
AnalysisMode = Literal["gemini_assisted", "deterministic", "deterministic_fallback"]
ProviderName = Literal["gemini", "deterministic"]
LimitationCode = Literal["SIMULATED_ONLY", "DATA_QUALITY_LIMITED", "SAMPLE_SIZE_LIMITED"]


class ClosedModel(BaseModel):
    """Base for immutable, extra-forbidding wire objects."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, str_strip_whitespace=True)

    @field_serializer("*", check_fields=False)
    def serialize_public_datetimes(self, value: object) -> object:
        """Keep reasoning timestamps inside the frozen RFC 3339 millisecond contract."""
        if isinstance(value, datetime):
            return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        return value


class ComponentName(StrEnum):
    TEMPORAL_PRECEDENCE = "temporal_precedence"
    AFFECTED_POPULATION_MATCH = "affected_population_match"
    STATISTICAL_ASSOCIATION = "statistical_association"
    FAULT_SIGNATURE_MATCH = "fault_signature_match"
    DATA_QUALITY_SCORE = "data_quality_score"


class SafeActionCode(StrEnum):
    SIM_INSPECT_ALIGNMENT_TREND = "SIM_INSPECT_ALIGNMENT_TREND"
    SIM_RECALIBRATE_AND_REPLAY = "SIM_RECALIBRATE_AND_REPLAY"
    SIM_ISOLATE_SITE_AND_RETEST = "SIM_ISOLATE_SITE_AND_RETEST"
    SIM_RECORD_CONTACT_INSPECTION = "SIM_RECORD_CONTACT_INSPECTION"
    SIM_VERIFY_CHAMBER_CONTROL = "SIM_VERIFY_CHAMBER_CONTROL"
    SIM_VERIFY_SOAK_DURATION = "SIM_VERIFY_SOAK_DURATION"
    SIM_COLLECT_MORE_EVIDENCE = "SIM_COLLECT_MORE_EVIDENCE"


class CandidateComponentsBrief(ClosedModel):
    temporal_precedence: float = Field(ge=0, le=1, allow_inf_nan=False)
    affected_population_match: float = Field(ge=0, le=1, allow_inf_nan=False)
    statistical_association: float = Field(ge=0, le=1, allow_inf_nan=False)
    fault_signature_match: float = Field(ge=0, le=1, allow_inf_nan=False)
    data_quality_score: float = Field(ge=0, le=1, allow_inf_nan=False)

    def value_for(self, component: ComponentName) -> float:
        return float(getattr(self, component.value))


class CandidateBrief(ClosedModel):
    hypothesis: Hypothesis
    score: float = Field(ge=0, le=1, allow_inf_nan=False)
    confidence_label: ConfidenceLabel
    score_version: Literal["candidate-score-v1"] = "candidate-score-v1"
    components: CandidateComponentsBrief
    evidence_ids: tuple[Identifier, ...] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def validate_candidate(self) -> "CandidateBrief":
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError("candidate evidence_ids must be unique")
        expected = (
            "strongly_supported" if self.score >= 0.75
            else "possible" if self.score >= 0.50
            else "insufficient_evidence"
        )
        if self.confidence_label != expected:
            raise ValueError("confidence_label must equal the frozen score mapping")
        return self


class EvidenceBrief(ClosedModel):
    evidence_id: Identifier
    evidence_version: int = Field(ge=1)
    incident_id: Identifier
    incident_version: int = Field(ge=1)
    evidence_type: EvidenceType
    metric_key: Identifier
    value_path: ValuePath
    value: Scalar
    unit: Annotated[str, StringConstraints(min_length=1, max_length=40)] | None
    sample_size: int = Field(ge=0)
    method_version: Identifier

    @model_validator(mode="after")
    def validate_scalar(self) -> "EvidenceBrief":
        if isinstance(self.value, float) and not isfinite(self.value):
            raise ValueError("evidence value must be finite")
        if isinstance(self.value, str) and not self.value:
            raise ValueError("string evidence value must be nonempty")
        return self


class IncidentBrief(ClosedModel):
    """Validated aggregate provider boundary; never a raw telemetry history."""

    schema_version: Literal["incident-brief-v1"] = "incident-brief-v1"
    incident_id: Identifier
    incident_version: int = Field(ge=1)
    candidates: tuple[CandidateBrief, ...] = Field(min_length=1, max_length=6)
    evidence: tuple[EvidenceBrief, ...] = Field(min_length=1, max_length=100)
    limitation_codes: tuple[LimitationCode, ...] = Field(
        default=("SIMULATED_ONLY",), min_length=1, max_length=3
    )
    simulated: Literal[True] = True

    @model_validator(mode="after")
    def validate_aggregate_boundary(self) -> "IncidentBrief":
        hypotheses = [item.hypothesis for item in self.candidates]
        if len(set(hypotheses)) != len(hypotheses):
            raise ValueError("candidate hypotheses must be unique")
        evidence_by_id = {item.evidence_id: item for item in self.evidence}
        if len(evidence_by_id) != len(self.evidence):
            raise ValueError("evidence IDs must be unique")
        for evidence in self.evidence:
            if (evidence.incident_id, evidence.incident_version) != (
                self.incident_id,
                self.incident_version,
            ):
                raise ValueError("all evidence must belong to the current incident version")
        for candidate in self.candidates:
            if not set(candidate.evidence_ids).issubset(evidence_by_id):
                raise ValueError("candidate references evidence outside the brief allowlist")
        if len(set(self.limitation_codes)) != len(self.limitation_codes):
            raise ValueError("limitation_codes must be unique")
        if "SIMULATED_ONLY" not in self.limitation_codes:
            raise ValueError("SIMULATED_ONLY limitation is required")
        _reject_private_truth(self.model_dump(mode="json"))
        return self

    def candidate_map(self) -> dict[Hypothesis, CandidateBrief]:
        return {item.hypothesis: item for item in self.candidates}

    def evidence_map(self) -> dict[str, EvidenceBrief]:
        return {item.evidence_id: item for item in self.evidence}


class CandidateScoreClaim(ClosedModel):
    claim_type: Literal["candidate_score"] = "candidate_score"
    hypothesis: Hypothesis
    asserted_score: float = Field(ge=0, le=1, allow_inf_nan=False)
    score_version: Literal["candidate-score-v1"] = "candidate-score-v1"
    evidence_ids: tuple[Identifier, ...] = Field(min_length=1, max_length=20)


class ComponentValueClaim(ClosedModel):
    claim_type: Literal["component_value"] = "component_value"
    hypothesis: Hypothesis
    component: ComponentName
    asserted_value: float = Field(ge=0, le=1, allow_inf_nan=False)
    evidence_ids: tuple[Identifier, ...] = Field(min_length=1, max_length=20)


class EvidenceObservationClaim(ClosedModel):
    claim_type: Literal["evidence_observation"] = "evidence_observation"
    hypothesis: Hypothesis
    evidence_id: Identifier
    evidence_value_path: ValuePath
    asserted_value: Scalar
    unit: Annotated[str, StringConstraints(min_length=1, max_length=40)] | None


class PopulationComparisonClaim(ClosedModel):
    claim_type: Literal["population_comparison"] = "population_comparison"
    hypothesis: Hypothesis
    evidence_id: Identifier
    evidence_value_path: ValuePath
    asserted_value: Scalar
    unit: Annotated[str, StringConstraints(min_length=1, max_length=40)] | None


class TemporalOrderClaim(ClosedModel):
    claim_type: Literal["temporal_order"] = "temporal_order"
    hypothesis: Hypothesis
    evidence_id: Identifier
    evidence_value_path: ValuePath
    asserted_value: Scalar
    unit: Annotated[str, StringConstraints(min_length=1, max_length=40)] | None


Claim = Annotated[
    CandidateScoreClaim
    | ComponentValueClaim
    | EvidenceObservationClaim
    | PopulationComparisonClaim
    | TemporalOrderClaim,
    Field(discriminator="claim_type"),
]


class Alternative(ClosedModel):
    hypothesis: Hypothesis
    score: float = Field(ge=0, le=1, allow_inf_nan=False)
    evidence_ids: tuple[Identifier, ...] = Field(min_length=1, max_length=20)


class RecommendedAction(ClosedModel):
    action_code: SafeActionCode
    hypothesis: Hypothesis
    evidence_ids: tuple[Identifier, ...] = Field(min_length=1, max_length=20)


class ReasoningOutput(ClosedModel):
    schema_version: Literal["reasoning-output-v2"] = "reasoning-output-v2"
    incident_id: Identifier
    incident_version: int = Field(ge=1)
    analysis_mode: AnalysisMode
    provider: ProviderName
    provider_model: Annotated[str, StringConstraints(min_length=1, max_length=120)] | None
    leading_hypothesis: Hypothesis
    leading_score: float = Field(ge=0, le=1, allow_inf_nan=False)
    confidence_label: ConfidenceLabel
    claims: tuple[Claim, ...] = Field(min_length=1, max_length=20)
    alternatives: tuple[Alternative, ...] = Field(default=(), max_length=4)
    recommended_actions: tuple[RecommendedAction, ...] = Field(min_length=1, max_length=4)
    limitation_codes: tuple[LimitationCode, ...] = Field(min_length=1, max_length=3)
    verification_status: Literal["pending"] = "pending"
    simulated: Literal[True] = True

    @model_validator(mode="after")
    def validate_collections(self) -> "ReasoningOutput":
        for values, label in (
            (self.alternatives, "alternative hypotheses"),
            (self.limitation_codes, "limitation codes"),
        ):
            if len(set(values if label == "limitation codes" else (x.hypothesis for x in values))) != len(values):
                raise ValueError(f"{label} must be unique")
        for item in (*self.claims, *self.alternatives, *self.recommended_actions):
            ids = getattr(item, "evidence_ids", ())
            if len(set(ids)) != len(ids):
                raise ValueError("evidence IDs must be unique within each object")
        action_keys = [(item.action_code, item.hypothesis) for item in self.recommended_actions]
        if len(set(action_keys)) != len(action_keys):
            raise ValueError("recommended actions must be unique")
        if "SIMULATED_ONLY" not in self.limitation_codes:
            raise ValueError("SIMULATED_ONLY limitation is required")
        if self.provider == "gemini" and self.analysis_mode != "gemini_assisted":
            raise ValueError("Gemini provider requires gemini_assisted mode")
        if self.provider == "deterministic" and self.analysis_mode == "gemini_assisted":
            raise ValueError("deterministic provider cannot claim Gemini assistance")
        if self.provider == "deterministic" and self.provider_model is not None:
            raise ValueError("deterministic provider has no hosted model")
        _reject_private_truth(self.model_dump(mode="json"))
        return self


class VerificationResult(ClosedModel):
    status: Literal["passed", "rejected"]
    reason_codes: tuple[str, ...] = ()
    verifier_version: Literal["reasoning-verifier-v1"] = "reasoning-verifier-v1"
    output: ReasoningOutput | None = None


class RenderedAnalysis(ClosedModel):
    template_version: Literal["reasoning-render-v1"] = "reasoning-render-v1"
    headline: str
    claim_sentences: tuple[str, ...]
    action_labels: tuple[str, ...]


class VerifiedAnalysis(ClosedModel):
    analysis_id: Identifier
    incident_id: Identifier
    incident_version: int = Field(ge=1)
    analysis_mode: AnalysisMode
    provider: ProviderName
    provider_model: str | None
    leading_hypothesis: Hypothesis
    leading_score: float = Field(ge=0, le=1, allow_inf_nan=False)
    confidence_label: ConfidenceLabel
    claims: tuple[Claim, ...]
    alternatives: tuple[Alternative, ...]
    recommended_actions: tuple[RecommendedAction, ...]
    limitation_codes: tuple[LimitationCode, ...]
    verification_status: Literal["passed"] = "passed"
    verifier_version: Literal["reasoning-verifier-v1"] = "reasoning-verifier-v1"
    render: RenderedAnalysis
    created_at: datetime
    simulated: Literal[True] = True

    @field_validator("created_at")
    @classmethod
    def created_at_must_be_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None or value.utcoffset().total_seconds() != 0:
            raise ValueError("created_at must be UTC")
        return value


_FORBIDDEN_TOKENS = (
    # Some private scenario values intentionally share spelling with public
    # analytical hypothesis enums; those hypothesis values are allowed. The
    # distinct scenario-B value and all private key/attribution tokens are not.
    "handler_site3_contact_degradation", "contact_false_reject",
    "fault_start_ordinal", "fault_end_ordinal", "formula_id", "private_config",
    "true_cause", "ground_truth", "confirmed_simulated_ground_truth",
    "scenario", "schedule", "confirmed",
)

_AMBIGUOUS_SCENARIO_VALUES = frozenset({"pkg_alignment_drift", "handler_thermal_instability"})
_HYPOTHESIS_KEYS = frozenset({"hypothesis", "leading_hypothesis"})


def _reject_private_truth(value: object) -> None:
    """Fail closed on exact private truth/schedule tokens at provider boundaries."""

    def walk(item: object, parent_key: str | None = None) -> None:
        if isinstance(item, dict):
            for key, nested in item.items():
                lowered = str(key).casefold()
                if any(token in lowered for token in _FORBIDDEN_TOKENS):
                    raise ValueError("private truth token is forbidden")
                walk(nested, lowered)
        elif isinstance(item, (list, tuple)):
            for nested in item:
                walk(nested, parent_key)
        elif isinstance(item, str):
            lowered = item.casefold()
            if any(token in lowered for token in _FORBIDDEN_TOKENS):
                raise ValueError("private truth token is forbidden")
            if lowered in _AMBIGUOUS_SCENARIO_VALUES and parent_key not in _HYPOTHESIS_KEYS:
                raise ValueError("private truth token is forbidden")

    walk(value)


def contains_private_truth(value: object) -> bool:
    try:
        _reject_private_truth(value)
    except ValueError:
        return True
    return False
