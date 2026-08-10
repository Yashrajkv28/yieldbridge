from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from yieldbridge_api.internal.routes.simulator import LeaseAckResponse, LeaseResponse


CONFIG = {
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


def test_internal_lease_config_is_closed_and_timestamp_serializes_exact_milliseconds() -> None:
    lease = LeaseResponse(
        lease_id="lease_fixture",
        lease_generation=1,
        simulator_instance_id="simulator-fixture",
        request_id="request-fixture",
        lease_expires_at=datetime(2026, 8, 5, 10, 30, 1, 123456, tzinfo=UTC),
        config=CONFIG,
    )
    payload = lease.model_dump(mode="json")
    assert payload["lease_expires_at"] == "2026-08-05T10:30:01.123Z"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z", payload["lease_expires_at"])

    with pytest.raises(ValidationError):
        LeaseResponse.model_validate(lease.model_dump() | {"config": CONFIG | {"extra": True}})


def test_internal_ack_timestamp_serializes_exact_milliseconds() -> None:
    response = LeaseAckResponse(
        run_id="run_01K1ABCD",
        lease_id="lease_fixture",
        lease_generation=1,
        state="running",
        acknowledged_at=datetime(2026, 8, 5, 10, 30, 1, 999999, tzinfo=UTC),
    )
    assert response.model_dump(mode="json")["acknowledged_at"] == "2026-08-05T10:30:01.999Z"
