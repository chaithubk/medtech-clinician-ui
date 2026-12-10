"""Subscribe-only MQTT binding (paho 1.6 on the device image, paho 2.x in dev)."""

from __future__ import annotations

import logging
from typing import Any

import paho.mqtt.client as mqtt

from .config import Settings
from .contract import ContractError, VitalsContract
from .state import DashboardState

log = logging.getLogger("clinician_ui.mqtt")


def _new_client() -> mqtt.Client:
    api = getattr(mqtt, "CallbackAPIVersion", None)
    if api is not None:  # paho >= 2.0
        return mqtt.Client(api.VERSION1)  # type: ignore[call-arg]
    return mqtt.Client()


class VitalsSubscriber:
    """Never publishes: edge-analytics and vitals-publisher are the single writers."""

    def __init__(self, settings: Settings, contract: VitalsContract, state: DashboardState) -> None:
        self._s = settings
        self._contract = contract
        self._state = state
        self._client = _new_client()
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_message = self._on_message
        self._client.reconnect_delay_set(min_delay=1, max_delay=30)

    def start(self) -> None:
        log.info("Connecting to MQTT %s:%d", self._s.mqtt_broker, self._s.mqtt_port)
        self._client.connect_async(self._s.mqtt_broker, self._s.mqtt_port, keepalive=60)
        self._client.loop_start()

    def stop(self) -> None:
        self._client.disconnect()
        self._client.loop_stop()

    def _on_connect(self, client: Any, _userdata: Any, _flags: Any, rc: int) -> None:
        if rc != 0:
            log.warning("MQTT connect refused rc=%s", rc)
            return
        if self._state.contract_failed:
            log.error("MQTT connected but vitals stream is disabled due to contract failure")
            return
        log.info("MQTT connected — subscribing to %s", self._s.mqtt_topic_vitals)
        client.subscribe(self._s.mqtt_topic_vitals, qos=self._s.mqtt_qos)
        self._state.on_connected()

    def _on_disconnect(self, _client: Any, _userdata: Any, rc: int) -> None:
        log.warning("MQTT disconnected rc=%s", rc)
        self._state.on_disconnected()

    def _on_message(self, _client: Any, _userdata: Any, msg: Any) -> None:
        if self._state.contract_failed:
            return
        log.info("Payload received on '%s': %d bytes", msg.topic, len(msg.payload))
        self.handle_payload(msg.topic, msg.payload)

    def handle_payload(self, topic: str, payload: bytes) -> None:
        try:
            vitals = self._contract.parse(payload)
        except ContractError as exc:
            log.error("Failed to parse vital payload: %s", exc)
            self._state.fail_closed(f"Contract violation on topic '{topic}': {exc}")
            return
        self._state.on_vitals(vitals)
        snap = self._state.snapshot()["vitals"] or {}
        log.info(
            "UI model updated — HR: %s  BP: %s  SpO2: %s  Temp: %s  Quality: %s",
            snap.get("hr"),
            snap.get("bp"),
            snap.get("o2"),
            snap.get("temp"),
            snap.get("quality"),
        )
