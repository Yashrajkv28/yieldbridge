from __future__ import annotations

import pytest
from pydantic import ValidationError

from yieldbridge_contracts import PrivateSimulationConfig


def valid_config() -> dict[str, object]:
    return {
        "run_id": "run_01K1ABCD",
        "seed": 7,
        "exact_scenario": "normal",
        "formula_id": "causal-model-v1",
        "station_baselines_version": "station-baselines-v1",
        "devices_per_lot": 1,
        "lot_count": 1,
        "speed_multiplier": 1,
        "fault": {"type": "normal"},
    }


def test_private_simulation_config_is_exact_and_closed() -> None:
    assert PrivateSimulationConfig.model_validate(valid_config()).fault.type == "normal"
    with pytest.raises(ValidationError):
        PrivateSimulationConfig.model_validate(valid_config() | {"unexpected": True})
    malformed = valid_config() | {"fault": {"type": "pkg_alignment_drift", "start_global_ordinal": 40}}
    with pytest.raises(ValidationError):
        PrivateSimulationConfig.model_validate(malformed)


def test_fault_literals_reject_changed_causal_parameters() -> None:
    changed = valid_config() | {
        "exact_scenario": "pkg_alignment_drift",
        "fault": {
            "type": "pkg_alignment_drift",
            "start_global_ordinal": 40,
            "ramp_devices": 60,
            "max_addition_um": 31,
        },
    }
    with pytest.raises(ValidationError):
        PrivateSimulationConfig.model_validate(changed)
