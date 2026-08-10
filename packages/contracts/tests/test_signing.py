from __future__ import annotations

import json

import pytest

from yieldbridge_contracts import MAX_SAFE_INTEGER, parse_json_strict, sign_event, verify_event_signature
from yieldbridge_contracts.signing import DuplicateJsonKeyError, UnsafeIntegerError


FIXTURE_SECRET = "yieldbridge-fixture-secret-v1"


def test_rfc8785_golden_lifecycle_signature() -> None:
    raw = b'{"device_id":null,"event_id":"evt_01K1FIXTURE1","event_type":"simulation.lifecycle","factory_id":"SIM-FAB-01","key_id":"fixture-v1","lot_id":null,"payload":{"mode":"normal","simulator_version":"1.0.0","speed_multiplier":1,"state":"running"},"schema_version":"1.0","sequence_number":1,"simulated":true,"simulation_run_id":"run_01K1ABCD","station_id":null,"timestamp":"2026-08-05T10:30:00.000Z"}'
    event = json.loads(raw)

    assert sign_event(event, FIXTURE_SECRET) == "LpmYXEawnVEGPqkvNQJ20sIlJMbjOpcsMEZYciINt7g"


def test_rfc8785_golden_nested_telemetry_signature_and_tamper_detection() -> None:
    raw = b'{"device_id":"DEV-01K1ABCD-0001-0001","event_id":"evt_01K1FIXTURE2","event_type":"telemetry.measurement","factory_id":"SIM-FAB-01","key_id":"fixture-v1","lot_id":"LOT-01K1ABCD-0001","payload":{"config_version":"pkg01-config-1","measurements":{"alignment_error_um":4.25},"sample_kind":"device_cycle","site_id":null,"station_state":"running"},"schema_version":"1.0","sequence_number":2,"simulated":true,"simulation_run_id":"run_01K1ABCD","station_id":"PKG-01","timestamp":"2026-08-05T10:30:01.000Z"}'
    event = json.loads(raw)
    event["signature"] = sign_event(event, FIXTURE_SECRET)

    assert event["signature"] == "QlzH9KJHPBQZkJRnLwzQRxv-w_9mIR_jymAP0kfP8oc"
    assert verify_event_signature(event, FIXTURE_SECRET) is True
    event["payload"]["measurements"]["alignment_error_um"] = 4.26
    assert verify_event_signature(event, FIXTURE_SECRET) is False


def test_strict_json_rejects_duplicate_and_unsafe_integer_boundaries() -> None:
    assert parse_json_strict(f'{{"n":{MAX_SAFE_INTEGER}}}'.encode()) == {"n": MAX_SAFE_INTEGER}
    with pytest.raises(UnsafeIntegerError):
        parse_json_strict(f'{{"n":{MAX_SAFE_INTEGER + 1}}}'.encode())
    with pytest.raises(DuplicateJsonKeyError):
        parse_json_strict(b'{"event_id":"one","event_id":"two"}')
