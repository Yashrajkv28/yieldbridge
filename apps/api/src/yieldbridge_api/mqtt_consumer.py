from __future__ import annotations

import logging
import threading

import paho.mqtt.client as mqtt

from yieldbridge_api.config import AppSettings
from yieldbridge_api.ingestion import EventIngestor

logger = logging.getLogger("yieldbridge.mqtt")


class MqttConsumer:
    def __init__(self, settings: AppSettings, ingestor: EventIngestor) -> None:
        self.settings = settings
        self.ingestor = ingestor
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="yieldbridge-api-consumer")
        self.connected = threading.Event()
        self.connection_error: str | None = None
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message

    def _on_connect(self, client: mqtt.Client, userdata: object, flags: object, reason_code: object, properties: object) -> None:
        if not getattr(reason_code, "is_failure", True):
            first = client.subscribe("yieldbridge/v1/+/+/+", qos=1)
            second = client.subscribe("yieldbridge/v1/+/+/+/+", qos=1)
            if first[0] != mqtt.MQTT_ERR_SUCCESS or second[0] != mqtt.MQTT_ERR_SUCCESS:
                self.connection_error = "subscription_failed"
            self.connected.set()
            logger.info("MQTT consumer subscribed", extra={"simulated": True})
        else:
            self.connection_error = str(reason_code)
            self.connected.set()
            logger.error("MQTT consumer connection rejected", extra={"reason_code": str(reason_code)})

    def _on_message(self, client: mqtt.Client, userdata: object, message: mqtt.MQTTMessage) -> None:
        try:
            self.ingestor.ingest(message.topic, bytes(message.payload))
        except Exception:
            logger.exception("MQTT event ingestion failed")

    def start(self) -> None:
        self.client.connect(self.settings.mqtt_host, self.settings.mqtt_port, self.settings.mqtt_keepalive_seconds)
        self.client.loop_start()
        if not self.connected.wait(timeout=5) or self.connection_error is not None:
            self.client.loop_stop()
            raise RuntimeError("MQTT consumer could not establish its validated subscription")

    def close(self) -> None:
        self.client.disconnect()
        self.client.loop_stop()
