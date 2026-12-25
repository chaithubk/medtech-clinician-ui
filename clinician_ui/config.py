"""Runtime settings, read from the environment (same variable names as the Qt build)."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Mapping, Optional, Tuple

from .contract_compat import pin_version_from_tag

INSTALLED_PIN = Path("/usr/share/medtech/contracts/contract-pin.json")
INSTALLED_SCHEMA = Path("/usr/share/medtech/contracts/schemas/vitals/vitals.schema.json")
REPO_ROOT = Path(__file__).resolve().parents[1]
LOCAL_PIN = REPO_ROOT / "contracts" / "contract-pin.json"
LOCAL_SCHEMA = REPO_ROOT / "contracts" / "schemas" / "vitals" / "vitals.schema.json"
PREDICTION_SCHEMA_DIRS = (
    Path("/usr/share/medtech/contracts/predictions"),  # device (medtech-system)
    Path("/usr/share/medtech/contracts/schemas/predictions"),  # container image
    REPO_ROOT / "contracts" / "schemas" / "predictions",  # checkout
)
PREDICTION_SCHEMA = "predictions.schema.json"
STATUS_SCHEMA = "prediction-status.schema.json"
ALARM_STATE_SCHEMA = "alarm-state.schema.json"
ALARM_ACK_SCHEMA = "alarm-ack.schema.json"
ALARM_SCHEMA_DIRS = (
    Path("/usr/share/medtech/contracts/alarms"),  # device (medtech-system)
    Path("/usr/share/medtech/contracts/schemas/alarms"),  # container image
    REPO_ROOT / "contracts" / "schemas" / "alarms",  # checkout
)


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


def resolve_schema_path(env: Mapping[str, str]) -> Path:
    """MEDTECH_VITALS_SCHEMA wins, then the pin's runtime/vendored paths, then defaults."""
    explicit = env.get("MEDTECH_VITALS_SCHEMA")
    if explicit:
        return Path(explicit)

    pin_path = Path(env["MEDTECH_CONTRACT_PIN"]) if env.get("MEDTECH_CONTRACT_PIN") else None
    pin = _first_existing(pin_path, INSTALLED_PIN, LOCAL_PIN)
    candidates: list[Optional[Path]] = []
    if pin is not None:
        try:
            consumer = json.loads(pin.read_text()).get("consumer", {})
        except (OSError, ValueError):
            consumer = {}
        for key in ("runtime_schema_path", "vendored_schema_path"):
            value = consumer.get(key)
            if value:
                path = Path(value)
                candidates.append(path if path.is_absolute() else REPO_ROOT / path)
    found = _first_existing(*candidates, LOCAL_SCHEMA, INSTALLED_SCHEMA)
    return found if found is not None else INSTALLED_SCHEMA


def resolve_pin_versions(env: Mapping[str, str]) -> Dict[str, str]:
    """Pinned contract versions ("3.0.0") for vitals and predictions, read from contract-pin.json.

    Raises ValueError if the pin is missing or a tag is not strict MAJOR.MINOR.PATCH.
    """
    pin_path = Path(env["MEDTECH_CONTRACT_PIN"]) if env.get("MEDTECH_CONTRACT_PIN") else None
    pin = _first_existing(pin_path, INSTALLED_PIN, LOCAL_PIN)
    if pin is None:
        raise ValueError("contract-pin.json not found")
    data = json.loads(pin.read_text())
    tags = {"vitals": data.get("pin", {}).get("tag") or data.get("tag")}
    tags["predictions"] = data.get("predictions", {}).get("tag") or tags["vitals"]
    return {kind: pin_version_from_tag(str(tag)) for kind, tag in tags.items()}


def resolve_prediction_schema_dir(env: Mapping[str, str]) -> Path:
    """MEDTECH_PREDICTIONS_SCHEMA_DIR wins, then the first directory holding both schemas."""
    explicit = env.get("MEDTECH_PREDICTIONS_SCHEMA_DIR")
    if explicit:
        return Path(explicit)
    for directory in PREDICTION_SCHEMA_DIRS:
        if (directory / PREDICTION_SCHEMA).is_file() and (directory / STATUS_SCHEMA).is_file():
            return directory
    return PREDICTION_SCHEMA_DIRS[0]


def resolve_alarm_schema_dir(env: Mapping[str, str]) -> Path:
    """MEDTECH_ALARMS_SCHEMA_DIR wins, then the first directory holding the schema."""
    explicit = env.get("MEDTECH_ALARMS_SCHEMA_DIR")
    if explicit:
        return Path(explicit)
    for directory in ALARM_SCHEMA_DIRS:
        if (directory / ALARM_STATE_SCHEMA).is_file():
            return directory
    return ALARM_SCHEMA_DIRS[0]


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
