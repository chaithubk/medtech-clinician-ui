import json
from pathlib import Path

from clinician_ui.config import LOCAL_SCHEMA, Settings, resolve_schema_path


def test_defaults():
    s = Settings.from_env({})
    assert (s.mqtt_broker, s.mqtt_port, s.mqtt_topic_vitals) == ("localhost", 1883, "medtech/vitals/latest")
    assert s.http_bind == "127.0.0.1"
    assert s.stale_timeout_ms == 5000


def test_env_overrides():
    s = Settings.from_env(
        {
            "MQTT_BROKER": "broker.lan",
            "MQTT_PORT": "8883",
            "DATA_STALE_TIMEOUT_MS": "25000",
            "UI_HTTP_PORT": "x",
        }
    )
    assert (s.mqtt_broker, s.mqtt_port, s.stale_timeout_ms, s.http_port) == ("broker.lan", 8883, 25000, 8080)


def test_explicit_schema_wins():
    assert resolve_schema_path({"MEDTECH_VITALS_SCHEMA": "/x/y.json"}) == Path("/x/y.json")


def test_pin_runtime_path_used(tmp_path, schema_copy):
    pin = tmp_path / "pin.json"
    pin.write_text(json.dumps({"consumer": {"runtime_schema_path": str(schema_copy)}}))
    assert resolve_schema_path({"MEDTECH_CONTRACT_PIN": str(pin)}) == schema_copy


def test_unreadable_pin_falls_back(tmp_path):
    pin = tmp_path / "pin.json"
    pin.write_text("{broken")
    assert resolve_schema_path({"MEDTECH_CONTRACT_PIN": str(pin)}) == LOCAL_SCHEMA
