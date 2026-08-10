from __future__ import annotations

import secrets
import socket

from yieldbridge_contracts.events import EventEnvelope, EventType


def event_topic(event: EventEnvelope) -> str:
    base = f"yieldbridge/v1/{event.factory_id}"
    if event.event_type == EventType.TELEMETRY_MEASUREMENT:
        return f"{base}/{event.station_id.value}/telemetry"
    if event.event_type == EventType.STATION_STATE_CHANGED:
        return f"{base}/{event.station_id.value}/state"
    if event.event_type == EventType.STATION_ALARM:
        return f"{base}/{event.station_id.value}/alarm"
    if event.event_type == EventType.DEVICE_TRANSITION:
        return f"{base}/device/transition"
    if event.event_type == EventType.TEST_RESULT:
        return f"{base}/test/result"
    if event.event_type == EventType.SIMULATION_LIFECYCLE:
        return f"{base}/simulation/lifecycle"
    raise ValueError("unsupported event type")


def topic_matches_event(topic: str, event: EventEnvelope) -> bool:
    return topic == event_topic(event)


def _encode_utf8(value: str) -> bytes:
    encoded = value.encode("utf-8")
    if len(encoded) > 65_535:
        raise ValueError("MQTT UTF-8 value is too long")
    return len(encoded).to_bytes(2, "big") + encoded


def mqtt311_connect_packet(client_id: str) -> bytes:
    """Build a minimal MQTT 3.1.1 clean-session CONNECT packet."""

    variable_header = b"\x00\x04MQTT\x04\x02\x00\x05"
    payload = _encode_utf8(client_id)
    remaining_length = len(variable_header) + len(payload)
    if remaining_length > 127:
        raise ValueError("Readiness CONNECT packet must use a one-byte remaining length")
    return bytes((0x10, remaining_length)) + variable_header + payload


def _receive_exact(connection: socket.socket, length: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < length:
        chunk = connection.recv(length - len(chunks))
        if not chunk:
            raise ConnectionError("MQTT broker closed before CONNACK")
        chunks.extend(chunk)
    return bytes(chunks)


def mqtt_connect_probe(host: str, port: int, timeout_seconds: float) -> bool:
    """Require a successful MQTT 3.1.1 CONNECT/CONNACK exchange.

    A listener that merely accepts TCP, returns another protocol, rejects the
    client, or stalls until the bounded timeout is not considered ready.
    """

    client_id = f"yieldbridge-health-{secrets.token_hex(4)}"
    packet = mqtt311_connect_packet(client_id)
    try:
        with socket.create_connection((host, port), timeout=timeout_seconds) as connection:
            connection.settimeout(timeout_seconds)
            connection.sendall(packet)
            connack = _receive_exact(connection, 4)
    except (OSError, ConnectionError, ValueError):
        return False

    packet_type_and_flags, remaining_length, acknowledge_flags, return_code = connack
    return (
        packet_type_and_flags == 0x20
        and remaining_length == 0x02
        # This probe sets Clean Session=1, so MQTT 3.1.1 requires
        # Session Present=0 in the successful CONNACK.
        and acknowledge_flags == 0x00
        and return_code == 0x00
    )
