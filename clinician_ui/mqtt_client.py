"""MQTT binding (paho 1.6 on the device image, paho 2.x in dev)."""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any, Optional

import paho.mqtt.client as mqtt

from .config import Settings, mqtt_credentials
from .contract import (
    AlarmAckContract,
    AlarmStateContract,
    ContractError,
    OutOfRangeError,
    PredictionContract,
    PredictionStatusContract,
    VersionMismatchError,
    VitalsContract,
)
from .state import DashboardState

log = logging.getLogger("clinician_ui.mqtt")


def _new_client() -> mqtt.Client:
    api = getattr(mqtt, "CallbackAPIVersion", None)
    if api is not None:  # paho >= 2.0
        return mqtt.Client(api.VERSION1)  # type: ignore[call-arg]
    return mqtt.Client()


class AcknowledgeError(Exception):
    """The request was not sent; the message is shown to the user."""


class VitalsSubscriber:
    """Publishes only acknowledgement requests; every other topic has another single writer."""

    def __init__(
        self,
        settings: Settings,
        contract: VitalsContract,
        state: DashboardState,
        prediction_contract: Optional[PredictionContract] = None,
        status_contract: Optional[PredictionStatusContract] = None,
        alarm_contract: Optional[AlarmStateContract] = None,
        ack_contract: Optional[AlarmAckContract] = None,
    ) -> None:
        self._s = settings
        self._contract = contract
        self._state = state
        self._prediction_contract = prediction_contract
        self._status_contract = status_contract
        self._alarm_contract = alarm_contract
        self._ack_contract = ack_contract
        self._client = _new_client()
        creds = mqtt_credentials()
        if creds:
            self._client.username_pw_set(*creds)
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

    def is_alive(self) -> bool:
        """Whether the network thread runs. It is silent about its own death, connected or not."""
        thread = self._client._thread  # paho has no public way to ask
        return thread is not None and thread.is_alive()

    def acknowledge(self, alarm_id: str, patient_id: Optional[str], actor_id: str) -> None:
        """Ask edge to acknowledge one alarm. It is acknowledged only when edge's list says so."""
        if self._ack_contract is None:
            raise AcknowledgeError("Acknowledging is not available on this device")
        if not self._state.can_acknowledge(alarm_id, patient_id):
            raise AcknowledgeError("This alarm can no longer be acknowledged")
        # paho would queue the request and send it after a reconnect, once the user saw it fail.
        if not self._client.is_connected():
            raise AcknowledgeError("No connection to the alarm service")
        request = {
            "version": self._ack_contract.pin_version,
            "ack_id": uuid.uuid4().hex,
            "alarm_id": alarm_id,
            "patient_id": patient_id,
            "actor_id": actor_id,
            "timestamp_ms": int(time.time() * 1000),
        }
        payload = json.dumps(request)
        self._ack_contract.parse(payload)
        self._client.publish(self._s.mqtt_topic_alarm_ack, payload, qos=1)
        log.info("Acknowledgement %s requested by %s for alarm %s", request["ack_id"], actor_id, alarm_id)

    def _on_connect(self, client: Any, _userdata: Any, _flags: Any, rc: int) -> None:
        if rc != 0:
            log.warning("MQTT connect refused rc=%s", rc)
            return
        log.info("MQTT connected — subscribing to %s", self._s.mqtt_topic_vitals)
        client.subscribe(self._s.mqtt_topic_vitals, qos=self._s.mqtt_qos)
        if self._prediction_contract is not None and self._status_contract is not None:
            log.info(
                "Subscribing to %s and %s",
                self._s.mqtt_topic_predictions,
                self._s.mqtt_topic_prediction_status,
            )
            client.subscribe(self._s.mqtt_topic_predictions, qos=self._s.mqtt_qos)
            client.subscribe(self._s.mqtt_topic_prediction_status, qos=self._s.mqtt_qos)
        if self._alarm_contract is not None:
            log.info("Subscribing to %s", self._s.mqtt_topic_alarm_state)
            client.subscribe(self._s.mqtt_topic_alarm_state, qos=self._s.mqtt_qos)
        self._state.on_connected()

    def _on_disconnect(self, _client: Any, _userdata: Any, rc: int) -> None:
        log.warning("MQTT disconnected rc=%s", rc)
        self._state.on_disconnected()

    def _on_message(self, _client: Any, _userdata: Any, msg: Any) -> None:
        log.info("Payload received on '%s': %d bytes", msg.topic, len(msg.payload))
        self.handle_payload(msg.topic, msg.payload, retained=bool(msg.retain))

    def handle_payload(self, topic: str, payload: bytes, retained: bool = False) -> None:
        if topic == self._s.mqtt_topic_alarm_state:
            self._handle_alarm_state(payload, retained)
            return
        if topic == self._s.mqtt_topic_predictions:
            self._handle_advisory(payload, self._prediction_contract, self._state.on_prediction)
            return
        if topic == self._s.mqtt_topic_prediction_status:
            self._handle_advisory(payload, self._status_contract, self._state.on_prediction_status)
            return
        try:
            vitals = self._contract.parse(payload)
        except VersionMismatchError:
            # ADR 0003: not a contract violation. The contract already logged and counted it;
            # keep the last valid state, the stale timer still applies.
            return
        except OutOfRangeError as exc:
            # ADR 0002: an implausible value is a faulty producer, not a broken contract.
            # Drop the payload, keep the last valid state; the stale timer still applies.
            log.warning("Dropped out-of-range vital payload on '%s': %s", topic, exc)
            return
        except ContractError as exc:
            log.error("Failed to parse vital payload: %s", exc)
            self._state.on_vitals_rejected(f"Contract violation on topic '{topic}': {exc}")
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

    def _handle_alarm_state(self, payload: bytes, retained: bool) -> None:
        """Alarms that cannot be read are reported as unavailable, never as "no alarms"."""
        if self._alarm_contract is None:
            return
        try:
            self._state.on_alarm_state(self._alarm_contract.parse(payload), retained)
        except ContractError as exc:
            log.error("Failed to parse alarm state: %s", exc)
            self._state.alarms_unavailable("Alarm data cannot be read")

    def _handle_advisory(self, payload: bytes, contract: Optional[Any], apply: Any) -> None:
        """A bad prediction hides the risk until the next valid one; vitals are unaffected."""
        if contract is None:
            return
        try:
            apply(contract.parse(payload))
        except VersionMismatchError:
            return  # logged and counted by the contract; keep the last advisory
        except ContractError as exc:
            log.error("Failed to parse %s payload: %s", contract.kind, exc)
            self._state.predictions_unavailable(f"Prediction contract violation: {exc}")
