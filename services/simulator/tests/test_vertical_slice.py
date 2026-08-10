from __future__ import annotations

import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
import pytest

from yieldbridge_simulator.config import SimulatorSettings
from yieldbridge_simulator.service import (
    ResponseLostError,
    acknowledge,
    build_vertical_slice_events,
    execute_acknowledged_lease,
    process_available_lease,
    request_lease,
)


LEASE = {
    "lease_id": "lease_stage2_fixture",
    "lease_generation": 1,
    "simulator_instance_id": "simulator-local-1",
    "request_id": "request-stage2-fixture",
    "lease_expires_at": "2099-08-05T10:30:30.000Z",
    "config": {
        "run_id": "run_STG2DEM0", "seed": 20260805, "exact_scenario": "normal",
        "formula_id": "causal-model-v1", "station_baselines_version": "station-baselines-v1",
        "devices_per_lot": 1, "lot_count": 1, "speed_multiplier": 100,
        "fault": {"type": "normal"},
    },
}


class RecordingPublisher:
    def __init__(self) -> None:
        self.messages: list[tuple[str, bytes]] = []
        self.closed = False

    def publish(self, topic: str, payload: bytes) -> None:
        self.messages.append((topic, payload))

    def close(self) -> None:
        self.closed = True


def _settings() -> SimulatorSettings:
    return SimulatorSettings(
        _env_file=None,
        simulator_service_token="service-fixture",
        mqtt_hmac_key_id="fixture-v1",
        mqtt_hmac_secret="yieldbridge-fixture-secret-v1",
    )


def test_zero_publish_before_failed_ack() -> None:
    created: list[RecordingPublisher] = []

    def publisher_factory(settings: SimulatorSettings) -> RecordingPublisher:
        publisher = RecordingPublisher()
        created.append(publisher)
        return publisher

    def failed_ack(settings: SimulatorSettings, lease: dict[str, object]) -> dict[str, object]:
        raise RuntimeError("ack failed")

    lease = deepcopy(LEASE)
    config_reference = lease["config"]
    with pytest.raises(RuntimeError, match="ack failed"):
        execute_acknowledged_lease(_settings(), lease, failed_ack, publisher_factory)

    assert created == []
    assert config_reference == {}
    assert lease["config"] is None


def test_ack_then_exact_four_station_trace_is_published() -> None:
    publisher = RecordingPublisher()
    calls: list[str] = []

    def ack(settings: SimulatorSettings, lease: dict[str, object]) -> dict[str, object]:
        calls.append("ack")
        return {"state": "running"}

    lease = deepcopy(LEASE)
    config_reference = lease["config"]
    count = execute_acknowledged_lease(_settings(), lease, ack, lambda settings: publisher)

    assert calls == ["ack"]
    assert count == len(publisher.messages) == 12
    assert publisher.closed is True
    assert config_reference == {}
    assert lease["config"] is None
    topics = [topic for topic, _ in publisher.messages]
    station_ids = {json.loads(payload)["station_id"] for _, payload in publisher.messages}
    for station in ("PKG-01", "PKG-02", "TST-01", "TST-02"):
        assert station in station_ids
    assert any(topic.endswith("/test/result") for topic in topics)


def test_vertical_slice_generation_is_deterministic_except_timestamps() -> None:
    events = build_vertical_slice_events(LEASE["config"], "fixture-v1", "yieldbridge-fixture-secret-v1")
    assert len(events) == 12
    assert events[0][0].endswith("/device/transition")
    decoded = [json.loads(payload) for _, payload in events]
    tst02 = [event for event in decoded if event["station_id"] == "TST-02"]
    assert [event["event_type"] for event in tst02] == [
        "device.transition", "test.result", "device.transition"
    ]
    assert [event["payload"].get("transition") for event in tst02] == ["enter", None, "exit"]
    assert sum(
        len(event["payload"]["measurements"])
        for event in decoded
        if event["event_type"] == "telemetry.measurement"
    ) == 22


def test_ack_response_loss_retries_identical_request_and_recovers_committed_ack() -> None:
    calls: list[tuple[str, dict[str, object], str]] = []
    response = {
        "run_id": "run_STG2DEM0",
        "lease_id": LEASE["lease_id"],
        "lease_generation": 1,
        "state": "running",
        "acknowledged_at": "2026-08-05T10:30:01.123Z",
    }

    def response_lost_then_recovered(
        url: str, body: dict[str, object], token: str
    ) -> tuple[int, dict[str, object] | None]:
        calls.append((url, dict(body), token))
        if len(calls) == 1:
            raise ResponseLostError("committed response lost")
        return 200, response

    result = acknowledge(
        _settings(), deepcopy(LEASE), response_lost_then_recovered,
        now_function=lambda: datetime(2026, 8, 5, 10, 30, tzinfo=UTC),
    )

    assert result == response
    assert len(calls) == 2
    assert calls[0] == calls[1]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("run_id", "run_01K1ABCD"),
        ("lease_id", "lease_wrong"),
        ("lease_generation", 2),
        ("state", "paused"),
    ],
)
def test_ack_response_identity_mismatch_fails_closed(field: str, value: object) -> None:
    response = {
        "run_id": "run_STG2DEM0",
        "lease_id": LEASE["lease_id"],
        "lease_generation": 1,
        "state": "running",
        "acknowledged_at": "2026-08-05T10:30:01.123Z",
    }
    response[field] = value

    with pytest.raises(RuntimeError, match="closed-schema validation"):
        acknowledge(
            _settings(),
            deepcopy(LEASE),
            lambda url, body, token: (200, response),
            now_function=lambda: datetime(2026, 8, 5, 10, 30, tzinfo=UTC),
        )


def test_validated_private_config_copy_is_cleared_after_event_construction(monkeypatch) -> None:
    captured: list[dict[str, object]] = []
    publisher = RecordingPublisher()

    def build(config: dict[str, object], key_id: str, secret: str) -> list[tuple[str, bytes]]:
        captured.append(config)
        return []

    monkeypatch.setattr("yieldbridge_simulator.service.build_vertical_slice_events", build)
    lease = deepcopy(LEASE)
    count = execute_acknowledged_lease(
        _settings(),
        lease,
        lambda settings, value: {"state": "running"},
        lambda settings: publisher,
    )

    assert count == 0
    assert captured == [{}]
    assert lease["config"] is None


@pytest.mark.parametrize("status", [401, 403, 409, 500])
def test_ack_non_200_fails_closed_zeroizes_and_never_publishes(status: int) -> None:
    lease = deepcopy(LEASE)
    config_reference = lease["config"]
    publishers: list[RecordingPublisher] = []

    def non_200_ack(settings: SimulatorSettings, value: dict[str, object]) -> dict[str, object]:
        def post(url: str, body: dict[str, object], token: str) -> tuple[int, None]:
            return status, None
        return acknowledge(
            settings, value, post,
            now_function=lambda: datetime(2026, 8, 5, 10, 30, tzinfo=UTC),
        )

    with pytest.raises(RuntimeError, match=f"safe status {status}"):
        execute_acknowledged_lease(
            _settings(), lease, non_200_ack,
            lambda settings: publishers.append(RecordingPublisher()) or publishers[-1],
        )
    assert publishers == []
    assert config_reference == {}
    assert lease["config"] is None


def test_expired_lease_fails_before_http_zeroizes_and_publishes_zero() -> None:
    lease = deepcopy(LEASE)
    lease["lease_expires_at"] = "2026-08-05T10:29:59.999Z"
    config_reference = lease["config"]
    post_calls: list[object] = []
    publishers: list[RecordingPublisher] = []

    def expired_ack(settings: SimulatorSettings, value: dict[str, object]) -> dict[str, object]:
        def post(url: str, body: dict[str, object], token: str) -> tuple[int, None]:
            post_calls.append(body)
            return 200, None
        return acknowledge(
            settings, value, post,
            now_function=lambda: datetime(2026, 8, 5, 10, 30, tzinfo=UTC),
        )

    with pytest.raises(RuntimeError, match="lease expired"):
        execute_acknowledged_lease(
            _settings(), lease, expired_ack,
            lambda settings: publishers.append(RecordingPublisher()) or publishers[-1],
        )
    assert post_calls == []
    assert publishers == []
    assert config_reference == {}


def test_initial_204_does_not_disable_later_poll(monkeypatch) -> None:
    outcomes = iter([None, deepcopy(LEASE)])
    processed: list[str] = []
    monkeypatch.setattr("yieldbridge_simulator.service.request_lease", lambda settings, request_id: next(outcomes))
    monkeypatch.setattr(
        "yieldbridge_simulator.service.execute_acknowledged_lease",
        lambda settings, lease: processed.append(lease["lease_id"]) or 12,
    )

    assert process_available_lease(_settings(), "request-repoll-fixture") is False
    assert process_available_lease(_settings(), "request-repoll-fixture") is True
    assert processed == [LEASE["lease_id"]]


@pytest.mark.parametrize(
    "mutation",
    [
        lambda body: body["config"].update({"unexpected": True}),
        lambda body: body["config"].pop("fault"),
        lambda body: body.update({"lease_expires_at": "2099-08-05T10:30:30.123456Z"}),
    ],
)
def test_malformed_private_lease_response_is_rejected_and_zeroized(monkeypatch, mutation) -> None:
    wire = deepcopy(LEASE)
    mutation(wire)
    config_reference = wire["config"]
    monkeypatch.setattr("yieldbridge_simulator.service._post_json", lambda url, body, token: (200, wire))

    with pytest.raises(RuntimeError, match="closed-schema validation"):
        request_lease(_settings(), "request-malformed-fixture")

    assert config_reference == {}
    assert wire["config"] is None
