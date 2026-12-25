"""Behaviour of static/app.js. Needs node, which GitHub's ubuntu runners provide."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from clinician_ui.state import DashboardState

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None and not os.environ.get("CI"), reason="node is not installed")


def run(*steps):
    assert NODE, "node is required in CI"
    out = subprocess.run(
        [NODE, str(ROOT / "tests/page/run_app.js"), str(ROOT / "clinician_ui/static/app.js")],
        input=json.dumps(steps),
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    return json.loads(out.stdout)


@pytest.fixture
def snapshot(clock, vitals):
    st = DashboardState(25000, clock=clock)
    st.on_connected()
    st.on_vitals(vitals)
    st.on_prediction(
        {"patient_id": vitals["patient_id"], "risk_score": 78.0, "risk_level": "HIGH", "timestamp_ms": 1}
    )
    return st.snapshot()


def test_page_shows_patient_vitals_and_risk(snapshot):
    (page,) = run({"event": snapshot})
    assert page["status"] == "Connected" and page["stale"] is False
    assert (page["patient"], page["hr"], page["risk"]) == ("SIM-0001", "112", "78%")


def test_page_turns_stale_by_itself_when_the_server_freezes(snapshot):
    _, fresh, stale, recovered = run(
        {"event": snapshot}, {"advance_s": 25}, {"advance_s": 1}, {"event": snapshot}
    )
    assert fresh["status"] == "Connected" and fresh["risk"] == "78%"
    assert stale["status"] == "Stale Data" and stale["stale"] is True
    assert stale["risk"] == "--" and stale["risk-reason"] == "Prediction stale"
    assert stale["age"] == "26s ago"
    assert recovered["status"] == "Connected" and recovered["risk"] == "78%"


def test_lost_connection_blanks_the_page(snapshot):
    _, lost = run({"event": snapshot}, {"error": True, "advance_s": 3})
    assert lost["status"] == "UI backend unreachable" and lost["stale"] is True
    assert (lost["patient"], lost["hr"], lost["risk"]) == ("--", "--", "--")


def _alarms(*items, available=True, reason="", age_s=0):
    return {"available": available, "reason": reason, "age_s": age_s, "timeout_s": 15, "items": list(items)}


def _item(priority="HIGH", state="ACTIVE_UNACKED", technical=False, label="Heart rate high"):
    return {
        "alarm_id": f"{label}-{priority}",
        "label": label,
        "priority": priority,
        "technical": technical,
        "state": state,
        "patient_id": None if technical else "SIM-0001",
        "raised_at_ms": 1765382400000,
    }


def test_no_alarms_is_shown_only_while_edge_confirms_it(snapshot):
    first, fresh, silent = run(
        {"event": {**snapshot, "alarms": _alarms()}}, {"advance_s": 15}, {"advance_s": 1}
    )
    assert first["alarm-status"] == fresh["alarm-status"] == "No alarms"
    assert silent["alarm-status"] == "Alarm monitoring unavailable: No message from the alarm service"


@pytest.mark.parametrize("alarms", [None, _alarms(available=False, reason="Waiting for the alarm service")])
def test_missing_alarm_data_is_never_no_alarms(snapshot, alarms):
    (page,) = run({"event": {**snapshot, "alarms": alarms}})
    assert page["alarm-status"].startswith("Alarm monitoring unavailable")


def test_alarm_row_says_everything_in_words(snapshot):
    (page,) = run({"event": {**snapshot, "alarms": _alarms(_item(), _item("LOW", technical=True))}})
    patient, technical = page["alarms"]
    assert page["alarm-status"] == ""
    assert (patient["alarm-priority"], patient["alarm-label"]) == ("HIGH", "Heart rate high")
    assert patient["alarm-patient"] == "Patient SIM-0001"
    assert patient["alarm-time"].startswith("Since ")
    assert (technical["alarm-priority"], technical["alarm-patient"]) == ("TECHNICAL LOW", "")
    assert "technical" in technical["classes"]


@pytest.mark.parametrize(
    "state,words,flashes",
    [
        ("ACTIVE_UNACKED", "", True),
        ("ACTIVE_ACKED", "Acknowledged", False),
        ("LATCHED_UNACKED", "No longer present, not acknowledged", True),
    ],
)
def test_only_unacknowledged_alarms_flash(snapshot, state, words, flashes):
    (page,) = run({"event": {**snapshot, "alarms": _alarms(_item(state=state))}})
    (row,) = page["alarms"]
    assert row["alarm-state"] == words
    assert ("unacked" in row["classes"]) is flashes


def test_silent_edge_keeps_the_alarm_on_screen_without_flashing(snapshot):
    _, silent = run({"event": {**snapshot, "alarms": _alarms(_item())}}, {"advance_s": 16})
    assert silent["alarm-status"].endswith("Last known alarms:")
    (row,) = silent["alarms"]
    assert "unknown" in row["classes"] and "unacked" not in row["classes"]


def test_unchanged_alarms_are_not_redrawn(snapshot):
    event = {"event": {**snapshot, "alarms": _alarms(_item())}}
    *_, page = run(event, {"advance_s": 5}, event)
    assert page["alarm_rebuilds"] == 1


def test_lost_connection_leaves_no_alarm_claim(snapshot):
    _, lost = run({"event": {**snapshot, "alarms": _alarms()}}, {"error": True})
    assert lost["alarm-status"] == "Alarm monitoring unavailable"


def test_page_always_says_it_is_a_demo():
    html = (ROOT / "clinician_ui/static/index.html").read_text()
    assert "Educational demo, not for clinical use" in html


SIGNED_OUT = {"configured": True, "user": None, "expires_in_s": 0}
SIGNED_IN = {"configured": True, "user": "nurse-01", "expires_in_s": 300}
FAILED = "Not acknowledged: no confirmation from the alarm service"


@pytest.fixture
def alarm_event(snapshot):
    return lambda state="ACTIVE_UNACKED": {
        "event": {**snapshot, "alarms": _alarms(_item(state=state))},
        "advance_s": 1,
    }


def test_without_users_the_page_says_so_and_offers_no_button(alarm_event):
    *_, page = run(alarm_event(), {"open": {"configured": False, "user": None, "expires_in_s": 0}})
    assert "alarm-ack" not in page["alarms"][0]
    assert page["session-user"].startswith("Sign-in is not set up")


def test_acknowledging_signed_out_asks_for_sign_in_and_sends_nothing(alarm_event):
    *_, asked, signed_in = run(
        alarm_event(),
        {"open": SIGNED_OUT},
        {"press": "ack"},
        {"submit": ["nurse-01", "123456"], "reply": [200, SIGNED_IN]},
    )
    assert asked["requests"] == [] and asked["sign_in_open"] is True
    assert signed_in["requests"] == [["/api/sign-in", {"user": "nurse-01", "pin": "123456"}]]
    assert signed_in["sign_in_open"] is False and signed_in["session-user"] == "Signed in: nurse-01"


def test_a_refused_sign_in_keeps_the_form_open_with_the_reason(alarm_event):
    *_, page = run(
        alarm_event(),
        {"open": SIGNED_OUT},
        {"press": "session-button"},
        {"submit": ["nurse-01", "000000"], "reply": [403, {"error": "Wrong user code or PIN"}]},
    )
    assert page["sign_in_open"] is True and page["sign-in-error"] == "Wrong user code or PIN"


def test_only_edge_can_show_an_alarm_as_acknowledged(alarm_event):
    *_, sent, confirmed = run(
        alarm_event(),
        {"open": SIGNED_IN},
        {"press": "ack", "reply": [200, SIGNED_IN]},
        alarm_event("ACTIVE_ACKED"),
    )
    assert sent["requests"] == [
        ["/api/acknowledge", {"alarm_id": "Heart rate high-HIGH", "patient_id": "SIM-0001"}]
    ]
    (row,) = sent["alarms"]
    assert row["alarm-state"] == "" and "unacked" in row["classes"]
    assert row["alarm-ack"] == "Acknowledging..."
    (row,) = confirmed["alarms"]
    assert row["alarm-state"] == "Acknowledged" and "alarm-ack" not in row


def test_no_confirmation_within_3_s_is_a_failure_and_the_alarm_keeps_flashing(alarm_event):
    *_, waiting, failed = run(
        alarm_event(),
        {"open": SIGNED_IN},
        {"press": "ack", "reply": [200, SIGNED_IN], "advance_s": 2},
        {"advance_s": 1},
    )
    assert waiting["alarms"][0]["alarm-message"] == ""
    (row,) = failed["alarms"]
    assert (
        row["alarm-message"] == FAILED and row["alarm-ack"] == "Acknowledge" and "unacked" in row["classes"]
    )


def test_a_refused_or_unanswered_request_is_shown_at_once(alarm_event):
    refused = [409, {"error": "No connection to the alarm service"}]
    *_, first, second = run(
        alarm_event(), {"open": SIGNED_IN}, {"press": "ack", "reply": refused}, {"press": "ack"}
    )
    assert first["alarms"][0]["alarm-message"] == "Not acknowledged: No connection to the alarm service"
    assert second["alarms"][0]["alarm-message"] == "Not acknowledged: the dashboard did not answer"


def test_an_ended_session_asks_for_sign_in_again(alarm_event):
    reply = [401, {"error": "Sign in to acknowledge"}]
    *_, page = run(alarm_event(), {"open": SIGNED_IN}, {"press": "ack", "reply": reply})
    assert page["sign_in_open"] is True and page["session-user"] == ""


def test_the_page_signs_out_by_itself_when_the_session_ends(snapshot):
    *_, before, after = run({"event": snapshot}, {"open": SIGNED_IN}, {"advance_s": 299}, {"advance_s": 1})
    assert before["session-user"] == "Signed in: nurse-01" and before["session-button"] == "Sign out"
    assert after["session-user"] == "" and after["session-button"] == "Sign in"


def test_a_press_right_after_the_rows_moved_is_ignored(snapshot):
    first, second = _item(label="Oxygen level low"), _item(label="Blood pressure low")
    acked = {**first, "state": "ACTIVE_ACKED"}
    *_, moved, later = run(
        {"event": {**snapshot, "alarms": _alarms(first, second)}, "advance_s": 1},
        {"open": SIGNED_IN},
        {"event": {**snapshot, "alarms": _alarms(second, acked)}},
        {"press": "ack", "advance_s": 1},
        {"press": "ack", "reply": [200, SIGNED_IN]},
    )
    assert moved["requests"] == []
    assert later["requests"][0][1]["alarm_id"] == second["alarm_id"]


def test_no_button_while_edge_is_silent(alarm_event):
    *_, page = run(alarm_event(), {"open": SIGNED_IN}, {"advance_s": 16})
    assert "alarm-ack" not in page["alarms"][0]
