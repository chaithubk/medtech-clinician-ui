"""Alarm list: what the screen may claim, and when."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from clinician_ui import __main__ as entry
from clinician_ui.config import ALARM_STATE_SCHEMA, LOCAL_PIN, Settings, resolve_alarm_schema_dir
from clinician_ui.contract import AlarmStateContract
from clinician_ui.mqtt_client import VitalsSubscriber
from clinician_ui.state import DashboardState

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "contracts" / "schemas" / "alarms"
TOPIC = "medtech/alarms/state"


def alarm(condition="HR_HIGH", priority="MEDIUM", state="ACTIVE_UNACKED", raised=1000, patient="A"):
    acked = state == "ACTIVE_ACKED"
    return {
        "alarm_id": f"{condition}-{patient}",
        "condition": condition,
        "kind": "patient" if patient else "technical",
        "priority": priority,
        "state": state,
        "patient_id": patient,
        "raised_at_ms": raised,
        "cleared_at_ms": 2000 if state == "LATCHED_UNACKED" else None,
        "ack": {"ack_id": "k", "actor_id": "u", "acked_at_ms": 1500} if acked else None,
    }


def message(*alarms, **changes):
    body = {
        "version": "3.1.0",
        "writer_session_id": "s",
        "sequence": 0,
        "timestamp_ms": 1,
        "alarms": list(alarms),
        **changes,
    }
    return json.dumps(body).encode()


@pytest.fixture
def ui(contract, clock):
    """A subscriber with alarms, its state, and a helper that delivers one message."""
    st = DashboardState(25000, clock=clock)
    alarms = AlarmStateContract(SCHEMA_DIR / ALARM_STATE_SCHEMA, "3.1.0")
    sub = VitalsSubscriber(Settings.from_env({}), contract, st, alarm_contract=alarms)
    sub._client = mock.MagicMock()

    def deliver(payload, retain=False):
        sub._on_message(None, None, SimpleNamespace(topic=TOPIC, payload=payload, retain=retain))
        return st.snapshot()["alarms"]

    return SimpleNamespace(sub=sub, state=st, deliver=deliver)


def test_subscribes_to_the_alarm_state(ui):
    client = mock.MagicMock()
    ui.sub._on_connect(client, None, {}, 0)
    assert mock.call(TOPIC, qos=1) in client.subscribe.call_args_list
    client.publish.assert_not_called()


def test_monitoring_is_unavailable_until_edge_speaks(ui):
    assert ui.state.snapshot()["alarms"]["available"] is False
    live = ui.deliver(message())
    assert (live["available"], live["items"], live["reason"]) == (True, [], "")


def test_retained_message_shows_alarms_but_is_not_proof_of_monitoring(ui):
    snap = ui.deliver(message(alarm()), retain=True)
    assert snap["available"] is False
    assert [i["label"] for i in snap["items"]] == ["Heart rate high"]
    assert ui.deliver(message(alarm()))["available"] is True


def test_silence_for_15_s_makes_monitoring_unavailable_and_keeps_the_alarms(ui, clock):
    ui.deliver(message(alarm()))
    clock.t += 15
    ui.state.tick()
    assert ui.state.snapshot()["alarms"]["available"] is True
    clock.t += 0.1
    pushed = []
    ui.state.subscribe(pushed.append)
    ui.state.tick()
    ui.state.tick()
    assert len(pushed) == 1
    snap = pushed[0]["alarms"]
    assert (snap["available"], snap["reason"]) == (False, "No message from the alarm service")
    assert len(snap["items"]) == 1
    assert ui.deliver(message())["available"] is True


@pytest.mark.parametrize("payload", [b"not json", message(version="4.0.0"), message(alarms=None)])
def test_unreadable_message_never_reads_as_no_alarms(ui, payload):
    ui.deliver(message(alarm()))
    snap = ui.deliver(payload)
    assert (snap["available"], snap["reason"]) == (False, "Alarm data cannot be read")
    assert len(snap["items"]) == 1


def test_order_is_priority_then_unacknowledged_then_oldest(ui):
    snap = ui.deliver(
        message(
            alarm("VITALS_REJECTED", "LOW", patient=None),
            alarm("HR_HIGH", "MEDIUM", raised=1),
            alarm("SPO2_LOW", "HIGH", "ACTIVE_ACKED", raised=1),
            alarm("HR_LOW", "HIGH", raised=3),
            alarm("BP_SYS_LOW", "HIGH", "LATCHED_UNACKED", raised=2),
        )
    )
    labels = [i["label"] for i in snap["items"]]
    assert labels == [
        "Blood pressure low",
        "Heart rate low",
        "Oxygen level low",
        "Heart rate high",
        "Vitals cannot be read",
    ]
    assert [i["technical"] for i in snap["items"]] == [False] * 4 + [True]


def test_unknown_condition_is_still_shown(ui):
    assert ui.deliver(message(alarm("NEW_RULE")))["items"][0]["label"] == "NEW RULE"


def test_alarms_do_not_touch_the_vitals_status(ui, vitals):
    ui.state.on_vitals(vitals)
    before = ui.state.snapshot()["status"]
    ui.deliver(b"broken")
    snap = ui.state.snapshot()
    assert (snap["status"], snap["global_error"]) == (before, "")


def test_missing_schema_disables_alarms_only(tmp_path):
    settings = Settings.from_env({"MEDTECH_ALARMS_SCHEMA_DIR": str(tmp_path)})
    st = DashboardState(25000)
    assert entry._load_alarm_contract(settings, st, "3.1.0") is None
    snap = st.snapshot()
    assert snap["alarms"]["reason"] == "Alarm schema is not installed"
    assert st.health()["ok"] is True


def test_message_is_ignored_without_a_schema(contract, clock):
    st = DashboardState(25000, clock=clock)
    VitalsSubscriber(Settings.from_env({}), contract, st).handle_payload(TOPIC, message())
    assert st.snapshot()["alarms"]["available"] is False


def test_schema_dir_defaults(monkeypatch, tmp_path):
    from clinician_ui import config

    assert resolve_alarm_schema_dir({}) == SCHEMA_DIR
    monkeypatch.setattr(config, "ALARM_SCHEMA_DIRS", (tmp_path,))
    assert resolve_alarm_schema_dir({}) == tmp_path


def test_pin_names_the_vendored_schema():
    pin = json.loads(LOCAL_PIN.read_text())["alarms"]
    assert "tag" not in pin  # one pin for every schema
    assert (ROOT / pin["schemas"][TOPIC]).is_file()
