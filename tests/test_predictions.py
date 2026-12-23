"""Sepsis risk display follows the prediction contract (telemetry-contract v2.2.0)."""

import json
from pathlib import Path
from unittest import mock

import pytest

from clinician_ui import __main__ as entry
from clinician_ui.config import (
    PREDICTION_SCHEMA,
    PREDICTION_SCHEMA_DIRS,
    STATUS_SCHEMA,
    Settings,
    resolve_prediction_schema_dir,
)
from clinician_ui.contract import ContractError, PredictionContract, PredictionStatusContract
from clinician_ui.mqtt_client import VitalsSubscriber
from clinician_ui.state import CONNECTED, DashboardState

SCHEMA_DIR = Path(__file__).resolve().parents[1] / "contracts" / "schemas" / "predictions"
PIN = Path(__file__).resolve().parents[1] / "contracts" / "contract-pin.json"
PREDICTION = {
    "version": "2.2.0",
    "patient_id": "patient-001",
    "timestamp_ms": 1746376801250,
    "risk_score": 78.42,
    "risk_level": "HIGH",
    "confidence": 0.7842,
    "features_used": 20,
    "model_latency_ms": 1.87,
    "vitals_version": "2.1.1",
    "vitals_timestamp": 1746376800000,
}


def status(value: str) -> bytes:
    return json.dumps(
        {"version": "2.2.0", "status": value, "model_path": "/m.tflite", "timestamp_ms": 1}
    ).encode()


@pytest.fixture
def sub(contract, clock, vitals):
    st = DashboardState(25000, clock=clock)
    s = VitalsSubscriber(
        Settings.from_env({}),
        contract,
        st,
        PredictionContract(SCHEMA_DIR / PREDICTION_SCHEMA),
        PredictionStatusContract(SCHEMA_DIR / STATUS_SCHEMA),
    )
    s._client = mock.MagicMock()
    st.on_vitals({**vitals, "patient_id": PREDICTION["patient_id"]})
    return s, st


def test_pin_records_prediction_contract():
    pin = json.loads(PIN.read_text())["predictions"]
    assert "tag" not in pin  # one contract pin: predictions follow the top-level tag
    for path in pin["schemas"].values():
        assert (PIN.parents[1] / path).is_file()


def test_connect_subscribes_to_prediction_topics(sub):
    s, st = sub
    client = mock.MagicMock()
    s._on_connect(client, None, {}, 0)
    topics = [c.args[0] for c in client.subscribe.call_args_list]
    assert topics == [
        "medtech/vitals/latest",
        "medtech/predictions/sepsis",
        "medtech/predictions/status",
    ]
    client.publish.assert_not_called()
    assert st.snapshot()["status"] == CONNECTED


def test_valid_prediction_is_displayed(sub):
    s, st = sub
    s.handle_payload("medtech/predictions/sepsis", json.dumps(PREDICTION).encode())
    p = st.snapshot()["prediction"]
    assert p == {
        "available": True,
        "reason": "",
        "risk": "78",
        "level": "HIGH",
        "age_s": 0,
        "timestamp": PREDICTION["timestamp_ms"],
    }


def test_degraded_status_hides_last_score(sub):
    s, st = sub
    s.handle_payload("medtech/predictions/sepsis", json.dumps(PREDICTION).encode())
    s.handle_payload("medtech/predictions/status", status("degraded"))
    assert st.snapshot()["prediction"] == {"available": False, "reason": "Model degraded"}
    s.handle_payload("medtech/predictions/status", status("ok"))
    assert st.snapshot()["prediction"]["reason"] == "Awaiting prediction"


def test_stale_prediction_expires_on_tick(sub, clock):
    s, st = sub
    s.handle_payload("medtech/predictions/sepsis", json.dumps(PREDICTION).encode())
    clock.t += 26
    assert st.snapshot()["prediction"]["reason"] == "Prediction stale"
    st.tick()
    assert st.snapshot()["prediction"]["reason"] == "Awaiting prediction"


def test_contract_violation_hides_prediction_until_the_next_valid_one(sub, vitals):
    s, st = sub
    bad = {**PREDICTION, "risk_score": 150}
    s.handle_payload("medtech/predictions/sepsis", json.dumps(bad).encode())
    snap = st.snapshot()
    assert snap["prediction"]["available"] is False
    assert "contract violation" in snap["prediction"]["reason"]
    raw = json.dumps({**vitals, "patient_id": PREDICTION["patient_id"]}).encode()
    s.handle_payload("medtech/vitals/latest", raw)
    snap = st.snapshot()
    assert snap["vitals"] is not None
    assert snap["global_error"] == ""
    s.handle_payload("medtech/predictions/sepsis", json.dumps(PREDICTION).encode())
    assert st.snapshot()["prediction"]["available"] is True


def test_predictions_ignored_without_contracts(contract, clock):
    st = DashboardState(25000, clock=clock)
    s = VitalsSubscriber(Settings.from_env({}), contract, st)
    client = mock.MagicMock()
    s._on_connect(client, None, {}, 0)
    assert client.subscribe.call_count == 1
    s.handle_payload("medtech/predictions/sepsis", json.dumps(PREDICTION).encode())
    assert st.snapshot()["prediction"]["available"] is False


def test_schema_dir_resolution(tmp_path):
    assert resolve_prediction_schema_dir({"MEDTECH_PREDICTIONS_SCHEMA_DIR": str(tmp_path)}) == tmp_path
    assert resolve_prediction_schema_dir({}) == SCHEMA_DIR
    with mock.patch("clinician_ui.config.PREDICTION_SCHEMA_DIRS", (tmp_path,)):
        assert resolve_prediction_schema_dir({}) == tmp_path
    assert SCHEMA_DIR in PREDICTION_SCHEMA_DIRS


def test_missing_schemas_disable_predictions_only(tmp_path, clock):
    st = DashboardState(25000, clock=clock)
    settings = Settings.from_env({"MEDTECH_PREDICTIONS_SCHEMA_DIR": str(tmp_path)})
    assert entry._load_prediction_contracts(settings, st, "2.2.0") == (None, None)
    assert "Cannot load prediction schema" in st.snapshot()["prediction"]["reason"]
    assert not st.contract_failed


def test_load_prediction_contracts(clock):
    st = DashboardState(25000, clock=clock)
    prediction, stat = entry._load_prediction_contracts(Settings.from_env({}), st, "2.2.0")
    assert isinstance(prediction, PredictionContract)
    assert isinstance(stat, PredictionStatusContract)
    with pytest.raises(ContractError):
        prediction.parse(b"[]")
