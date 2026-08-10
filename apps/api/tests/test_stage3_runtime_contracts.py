from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from yieldbridge_api.api.routes.simulations import SimulationRun
from yieldbridge_api.commands import command_source_state_valid
from yieldbridge_api.internal.routes.commands import CommandAck, CommandAckResponse, CommandDelivery
from yieldbridge_api.provisioning import select_blinded_scenario


FIXTURE_SECRET = "yieldbridge-selector-fixture-secret-v1"


@pytest.mark.parametrize(
    ("seed", "scenario"),
    [
        (0, "pkg_alignment_drift"),
        (2, "handler_site3_contact_degradation"),
        (3, "handler_thermal_instability"),
    ],
)
def test_frozen_blinded_selector_fixtures(seed: int, scenario: str) -> None:
    assert select_blinded_scenario(seed, FIXTURE_SECRET) == scenario


def test_public_simulation_model_is_closed_and_blinded() -> None:
    payload = {
        "run_id": "run_01K1ABCD", "run_token": "01K1ABCD", "factory_id": "SIM-FAB-01",
        "source_run_id": None, "mode": "blinded_fault", "state": "provisioning",
        "desired_state": None, "health": "healthy", "seed": 2, "speed_multiplier": 10,
        "devices_per_lot": 100, "lot_count": 2, "version": 1,
        "last_issued_command_version": 0, "last_applied_command_version": 0,
        "pending_command_id": None, "simulator_version": None,
        "created_at": datetime(2026, 8, 5, 10, 30, 1, 123456, tzinfo=UTC),
        "started_at": None, "completed_at": None, "failure_code": None, "simulated": True,
    }
    run = SimulationRun.model_validate(payload)
    dumped = run.model_dump(mode="json")
    assert dumped["created_at"] == "2026-08-05T10:30:01.123Z"
    assert "exact_scenario" not in dumped
    with pytest.raises(ValidationError):
        SimulationRun.model_validate(payload | {"exact_scenario": "handler_thermal_instability"})


def test_internal_command_models_are_closed_and_millisecond_exact() -> None:
    delivery = CommandDelivery(
        command_id="cmd_" + "a" * 32, run_id="run_01K1ABCD", command_version=1,
        command_type="pause", desired_state="paused", delivery_attempt=1,
        ack_deadline=datetime(2026, 8, 5, 10, 30, 1, 999999, tzinfo=UTC),
    )
    assert delivery.model_dump(mode="json")["ack_deadline"] == "2026-08-05T10:30:01.999Z"
    response = CommandAckResponse(
        run_id="run_01K1ABCD", command_id="cmd_" + "a" * 32, command_version=1,
        status="applied", public_run_version=3, applied_state="paused",
        acknowledged_at=datetime(2026, 8, 5, 10, 30, 2, 1, tzinfo=UTC),
    )
    assert response.model_dump(mode="json")["acknowledged_at"].endswith(".000Z")
    with pytest.raises(ValidationError):
        CommandAck.model_validate({
            "simulator_instance_id": "simulator-fixture", "lease_id": "lease-fixture",
            "lease_generation": 1, "command_id": "cmd_fixture", "outcome": "failed",
            "observed_state": "failed", "safe_failure_code": "unsafe text!", "extra": True,
        })


def test_simulator_failure_code_is_a_small_closed_allowlist() -> None:
    base = {
        "simulator_instance_id": "simulator-fixture", "lease_id": "lease-fixture",
        "lease_generation": 1, "command_id": "cmd_fixture", "outcome": "failed",
        "observed_state": "failed",
    }
    assert CommandAck.model_validate(base | {"safe_failure_code": "simulator_apply_failed"})
    for unsafe in ("pkg_alignment_drift", "CONTACT_FALSE_REJECT", "arbitrary_text"):
        with pytest.raises(ValidationError):
            CommandAck.model_validate(base | {"safe_failure_code": unsafe})


def test_terminal_run_state_cannot_accept_or_ack_a_racing_command() -> None:
    assert command_source_state_valid("pause", "running")
    assert command_source_state_valid("resume", "paused")
    assert not command_source_state_valid("pause", "completed")
    assert not command_source_state_valid("reset", "completed")
    assert not command_source_state_valid("activate_blinded_fault", "failed")
