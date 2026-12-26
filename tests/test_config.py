from pathlib import Path

import pytest

from clinician_ui.config import (
    Settings,
    resolve_alarm_schema_dir,
    resolve_prediction_schema_dir,
    resolve_schema_path,
)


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


@pytest.mark.parametrize(
    "env,root", [({}, "/usr/share/medtech/contracts"), ({"MEDTECH_CONTRACTS_DIR": "/c"}, "/c")]
)
def test_all_schemas_come_from_one_directory(env, root):
    assert resolve_schema_path(env) == Path(root, "vitals", "vitals.schema.json")
    assert resolve_prediction_schema_dir(env) == Path(root, "predictions")
    assert resolve_alarm_schema_dir(env) == Path(root, "alarms")


def test_explicit_schema_dirs_win():
    env = {
        "MEDTECH_CONTRACTS_DIR": "/c",
        "MEDTECH_PREDICTIONS_SCHEMA_DIR": "/p",
        "MEDTECH_ALARMS_SCHEMA_DIR": "/a",
    }
    assert resolve_prediction_schema_dir(env) == Path("/p")
    assert resolve_alarm_schema_dir(env) == Path("/a")
