"""Runtime settings, read from the environment (same variable names as the Qt build)."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Mapping, Optional, Tuple

from .contract_compat import pin_version_from_tag

# Same layout on the device (medtech-system recipe) and in the container image.
CONTRACTS_DIR = Path("/usr/share/medtech/contracts")
INSTALLED_PIN = CONTRACTS_DIR / "contract-pin.json"
LOCAL_PIN = Path(__file__).resolve().parents[1] / "contracts" / "contract-pin.json"
VITALS_SCHEMA = "vitals.schema.json"
PREDICTION_SCHEMA = "predictions.schema.json"
STATUS_SCHEMA = "prediction-status.schema.json"
ALARM_STATE_SCHEMA = "alarm-state.schema.json"
ALARM_ACK_SCHEMA = "alarm-ack.schema.json"


def _int(env: Mapping[str, str], key: str, default: int) -> int:
    try:
        return int(env.get(key, default))
    except (TypeError, ValueError):
        return default


def _first_existing(*paths: Optional[Path]) -> Optional[Path]:
    for path in paths:
        if path is not None and path.is_file():
            return path
    return None


def _contracts_dir(env: Mapping[str, str]) -> Path:
    return Path(env.get("MEDTECH_CONTRACTS_DIR") or CONTRACTS_DIR)


def resolve_schema_path(env: Mapping[str, str]) -> Path:
    """MEDTECH_VITALS_SCHEMA wins, then the vitals schema in the contracts directory."""
    return Path(env.get("MEDTECH_VITALS_SCHEMA") or _contracts_dir(env) / "vitals" / VITALS_SCHEMA)


def resolve_pin_versions(env: Mapping[str, str]) -> Dict[str, str]:
    """Pinned contract versions ("3.0.0") for vitals and predictions, read from contract-pin.json.

    Raises ValueError if the pin is missing or a tag is not strict MAJOR.MINOR.PATCH.
    """
    pin_path = Path(env["MEDTECH_CONTRACT_PIN"]) if env.get("MEDTECH_CONTRACT_PIN") else None
    pin = _first_existing(pin_path, INSTALLED_PIN, LOCAL_PIN)
    if pin is None:
        raise ValueError("contract-pin.json not found")
    version = pin_version_from_tag(str(json.loads(pin.read_text()).get("tag")))
    return {"vitals": version, "predictions": version}


def resolve_prediction_schema_dir(env: Mapping[str, str]) -> Path:
    """MEDTECH_PREDICTIONS_SCHEMA_DIR wins, then the contracts directory."""
    return Path(env.get("MEDTECH_PREDICTIONS_SCHEMA_DIR") or _contracts_dir(env) / "predictions")


def resolve_alarm_schema_dir(env: Mapping[str, str]) -> Path:
    """MEDTECH_ALARMS_SCHEMA_DIR wins, then the contracts directory."""
    return Path(env.get("MEDTECH_ALARMS_SCHEMA_DIR") or _contracts_dir(env) / "alarms")


def mqtt_credentials(env: Optional[Mapping[str, str]] = None) -> Optional[Tuple[str, str]]:
    """Broker credentials from the environment, or None for an anonymous connection.

    MQTT_USERNAME selects the account. The password is read from the file named by
    MQTT_PASSWORD_FILE (systemd LoadCredential), else MQTT_PASSWORD, so no secret is
    baked into an image or a repo.
    """
    env = os.environ if env is None else env
    user = env.get("MQTT_USERNAME", "")
    if not user:
        return None
    path = env.get("MQTT_PASSWORD_FILE", "")
    if path:
        with open(path, encoding="utf-8") as fh:
            return user, fh.read().strip()
    return user, env.get("MQTT_PASSWORD", "")


@dataclass(frozen=True)
class Settings:
    mqtt_broker: str
    mqtt_port: int
    mqtt_topic_vitals: str
    mqtt_topic_predictions: str
    mqtt_topic_prediction_status: str
    mqtt_topic_alarm_state: str
    mqtt_topic_alarm_ack: str
    mqtt_qos: int
    status_interval_ms: int
    stale_timeout_ms: int
    schema_path: Path
    prediction_schema_dir: Path
    alarm_schema_dir: Path
    http_bind: str
    http_port: int
    users_file: Optional[Path]

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "Settings":
        env = os.environ if env is None else env
        return cls(
            mqtt_broker=env.get("MQTT_BROKER", "localhost"),
            mqtt_port=_int(env, "MQTT_PORT", 1883),
            mqtt_topic_vitals=env.get("MQTT_TOPIC_VITALS", "medtech/vitals/latest"),
            mqtt_topic_predictions=env.get("MQTT_TOPIC_PREDICTIONS", "medtech/predictions/sepsis"),
            mqtt_topic_prediction_status=env.get("MQTT_TOPIC_STATUS", "medtech/predictions/status"),
            mqtt_topic_alarm_state=env.get("MQTT_TOPIC_ALARM_STATE", "medtech/alarms/state"),
            mqtt_topic_alarm_ack=env.get("MQTT_TOPIC_ALARM_ACK", "medtech/alarms/ack"),
            mqtt_qos=_int(env, "MQTT_QOS", 1),
            status_interval_ms=_int(env, "STATUS_UPDATE_INTERVAL_MS", 1000),
            stale_timeout_ms=_int(env, "DATA_STALE_TIMEOUT_MS", 5000),
            schema_path=resolve_schema_path(env),
            prediction_schema_dir=resolve_prediction_schema_dir(env),
            alarm_schema_dir=resolve_alarm_schema_dir(env),
            # Loopback by default; deployments opt in to LAN exposure explicitly.
            http_bind=env.get("UI_HTTP_BIND", "127.0.0.1"),
            http_port=_int(env, "UI_HTTP_PORT", 8080),
            users_file=Path(env["UI_USERS_FILE"]) if env.get("UI_USERS_FILE") else None,
        )
