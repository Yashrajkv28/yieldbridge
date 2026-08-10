from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NormalFault(ClosedModel):
    type: Literal["normal"]


class PackageAlignmentDriftFault(ClosedModel):
    type: Literal["pkg_alignment_drift"]
    start_global_ordinal: Literal[40]
    ramp_devices: Literal[60]
    max_addition_um: Literal[32]


class HandlerSite3ContactFault(ClosedModel):
    type: Literal["handler_site3_contact_degradation"]
    site_id: Literal[3]
    first_site_exposure_index: Literal[11]
    ramp_site_exposures: Literal[40]
    max_addition_mohm: Literal[220]


class HandlerThermalInstabilityFault(ClosedModel):
    type: Literal["handler_thermal_instability"]
    start_global_ordinal: Literal[40]
    amplitude_c: Literal[14]
    period_devices: Literal[8]


PrivateFaultConfig = Annotated[
    NormalFault | PackageAlignmentDriftFault | HandlerSite3ContactFault | HandlerThermalInstabilityFault,
    Field(discriminator="type"),
]


class PrivateSimulationConfig(ClosedModel):
    run_id: str = Field(pattern=r"^run_[0-9A-HJKMNP-TV-Z]{8}$")
    seed: int = Field(ge=0, le=4_294_967_295)
    exact_scenario: Literal[
        "normal",
        "pkg_alignment_drift",
        "handler_site3_contact_degradation",
        "handler_thermal_instability",
    ]
    formula_id: Literal["causal-model-v1"]
    station_baselines_version: Literal["station-baselines-v1"]
    devices_per_lot: int = Field(ge=1, le=200)
    lot_count: int = Field(ge=1, le=20)
    speed_multiplier: float = Field(ge=0.1, le=100)
    fault: PrivateFaultConfig

    @model_validator(mode="after")
    def scenario_matches_fault(self) -> PrivateSimulationConfig:
        if self.exact_scenario != self.fault.type:
            raise ValueError("exact_scenario must match fault.type")
        return self
