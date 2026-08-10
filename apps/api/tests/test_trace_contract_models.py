from __future__ import annotations

import json
from datetime import UTC, datetime

from yieldbridge_api.api.routes.traceability import LotSummary, Measurement, TraceEvent
from yieldbridge_contracts import StationId


def test_public_trace_timestamps_are_rfc3339_milliseconds() -> None:
    timestamp = datetime(2026, 8, 6, 4, 48, 27, 231456, tzinfo=UTC)
    event = TraceEvent(
        event_id="evt_timestamp_contract",
        timestamp=timestamp,
        sequence_number=1,
        station_id=StationId.PKG_01,
        route_step=1,
        kind="telemetry",
        state="recorded",
        site_id=None,
        measurements=[
            Measurement(
                name="alignment_error_um",
                value=3.2,
                unit="um",
                quality="valid",
                event_timestamp=timestamp,
            )
        ],
        data_quality_warning_codes=[],
    )

    payload = json.loads(event.model_dump_json())

    assert payload["timestamp"] == "2026-08-06T04:48:27.231Z"
    assert payload["measurements"][0]["event_timestamp"] == "2026-08-06T04:48:27.231Z"


def test_public_lot_timestamps_use_the_same_contract() -> None:
    timestamp = datetime(2026, 8, 6, 4, 48, 27, 131999, tzinfo=UTC)
    lot = LotSummary(
        lot_id="LOT-STG2DEM0-0001",
        simulation_run_id="run_STG2DEM0",
        ordinal=1,
        status="completed",
        planned_devices=1,
        completed_devices=1,
        pass_count=1,
        fail_count=0,
        yield_value=1.0,
        data_status="available",
        started_at=timestamp,
        completed_at=timestamp,
    )

    payload = json.loads(lot.model_dump_json())

    assert payload["started_at"] == "2026-08-06T04:48:27.131Z"
    assert payload["completed_at"] == "2026-08-06T04:48:27.131Z"
