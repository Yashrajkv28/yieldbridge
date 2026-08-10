from __future__ import annotations

from types import TracebackType

from yieldbridge_contracts.mqtt import mqtt311_connect_packet, mqtt_connect_probe


class FakeConnection:
    def __init__(self, response: bytes) -> None:
        self.response = bytearray(response)
        self.sent = b""
        self.timeout: float | None = None

    def __enter__(self) -> FakeConnection:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        return None

    def settimeout(self, timeout: float) -> None:
        self.timeout = timeout

    def sendall(self, packet: bytes) -> None:
        self.sent = packet

    def recv(self, length: int) -> bytes:
        result = bytes(self.response[:length])
        del self.response[:length]
        return result


def test_mqtt_connect_probe_accepts_valid_connack(monkeypatch) -> None:
    connection = FakeConnection(b"\x20\x02\x00\x00")
    monkeypatch.setattr(
        "yieldbridge_contracts.mqtt.socket.create_connection",
        lambda address, timeout: connection,
    )

    assert mqtt_connect_probe("broker", 1883, 0.5) is True
    assert connection.sent.startswith(b"\x10")
    assert b"MQTT\x04" in connection.sent
    assert connection.timeout == 0.5


def test_mqtt_connect_probe_rejects_plain_tcp_response(monkeypatch) -> None:
    connection = FakeConnection(b"HTTP")
    monkeypatch.setattr(
        "yieldbridge_contracts.mqtt.socket.create_connection",
        lambda address, timeout: connection,
    )

    assert mqtt_connect_probe("plain-tcp-listener", 1883, 0.5) is False


def test_mqtt_connect_probe_rejects_refused_connack(monkeypatch) -> None:
    connection = FakeConnection(b"\x20\x02\x00\x05")
    monkeypatch.setattr(
        "yieldbridge_contracts.mqtt.socket.create_connection",
        lambda address, timeout: connection,
    )

    assert mqtt_connect_probe("broker", 1883, 0.5) is False


def test_mqtt_connect_probe_rejects_session_present_for_clean_session(monkeypatch) -> None:
    connection = FakeConnection(b"\x20\x02\x01\x00")
    monkeypatch.setattr(
        "yieldbridge_contracts.mqtt.socket.create_connection",
        lambda address, timeout: connection,
    )

    assert mqtt_connect_probe("broker", 1883, 0.5) is False


def test_mqtt_connect_packet_is_bounded_mqtt311() -> None:
    packet = mqtt311_connect_packet("yieldbridge-test")

    assert packet[0] == 0x10
    assert packet[1] == len(packet) - 2
    assert packet[2:12] == b"\x00\x04MQTT\x04\x02\x00\x05"
