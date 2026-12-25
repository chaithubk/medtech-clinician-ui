"""Sign-in and acknowledgement requests: who may send one, and what is sent."""

import http.client
import json
import threading
from types import SimpleNamespace
from unittest import mock

import pytest

from clinician_ui import __main__ as entry
from clinician_ui import auth
from clinician_ui.auth import Sessions, SignInError, hash_pin
from clinician_ui.config import ALARM_ACK_SCHEMA, ALARM_STATE_SCHEMA, Settings
from clinician_ui.contract import AlarmAckContract, AlarmStateContract
from clinician_ui.mqtt_client import VitalsSubscriber
from clinician_ui.server import DashboardServer
from clinician_ui.state import DashboardState
from test_alarms import SCHEMA_DIR, alarm, message

ALARM = {"alarm_id": "HR_HIGH-A", "patient_id": "A"}


@pytest.fixture
def users(tmp_path):
    path = tmp_path / "users.json"
    path.write_text(json.dumps({"nurse-01": hash_pin("123456", iterations=1000)}))
    return path


@pytest.fixture
def ui(contract, clock, users):
    """A running dashboard with one live alarm, and a browser that keeps its cookie."""
    state = DashboardState(25000, clock=clock)
    settings = Settings.from_env({})
    sub = VitalsSubscriber(
        settings,
        contract,
        state,
        alarm_contract=AlarmStateContract(SCHEMA_DIR / ALARM_STATE_SCHEMA, "3.1.0"),
        ack_contract=AlarmAckContract(SCHEMA_DIR / ALARM_ACK_SCHEMA, "3.1.0"),
    )
    sub._client = mock.MagicMock()
    sub.handle_payload("medtech/alarms/state", message(alarm()))
    server = DashboardServer(("127.0.0.1", 0), state, Sessions(users, clock))
    server.acknowledge = sub.acknowledge
    threading.Thread(target=server.serve_forever, daemon=True).start()
    browser = {"cookie": ""}

    def send(method, path, body=None, ctype="application/json"):
        conn = http.client.HTTPConnection(*server.server_address, timeout=5)
        data = body if isinstance(body, (str, type(None))) else json.dumps(body)
        conn.request(method, path, data, {"Content-Type": ctype, "Cookie": browser["cookie"]})
        resp = conn.getresponse()
        if resp.getheader("Set-Cookie"):
            browser["set_cookie"] = resp.getheader("Set-Cookie")
            browser["cookie"] = browser["set_cookie"].split(";")[0]
        return resp.status, json.loads(resp.read())

    yield SimpleNamespace(send=send, sub=sub, server=server, browser=browser, published=sub._client.publish)
    server.shutdown()
    server.server_close()


def sign_in(ui, pin="123456", user="nurse-01"):
    return ui.send("POST", "/api/sign-in", {"user": user, "pin": pin})


def test_a_signed_in_user_sends_one_contract_valid_request(ui):
    assert sign_in(ui) == (200, {"configured": True, "user": "nurse-01", "expires_in_s": 300})
    assert ui.send("POST", "/api/acknowledge", ALARM)[0] == 200
    ((topic, payload), options), *others = ui.published.call_args_list
    request = AlarmAckContract(SCHEMA_DIR / ALARM_ACK_SCHEMA, "3.1.0").parse(payload)
    assert (topic, options, others) == ("medtech/alarms/ack", {"qos": 1}, [])  # not retained
    assert {k: request[k] for k in ("alarm_id", "patient_id", "actor_id", "version")} == {
        **ALARM,
        "actor_id": "nurse-01",
        "version": "3.1.0",
    }
    # Asking is not acknowledging: only edge's list changes the alarm.
    assert ui.server.state.snapshot()["alarms"]["items"][0]["state"] == "ACTIVE_UNACKED"


def test_the_cookie_is_hidden_from_scripts_and_other_sites(ui):
    sign_in(ui)
    assert "HttpOnly" in ui.browser["set_cookie"] and "SameSite=Strict" in ui.browser["set_cookie"]


@pytest.mark.parametrize("cookie", ["", "clinician_session=guess", "clinician_session"])
def test_without_a_session_nothing_is_published(ui, cookie):
    ui.browser["cookie"] = cookie
    assert ui.send("POST", "/api/acknowledge", ALARM)[0] == 401
    ui.published.assert_not_called()


def test_signing_out_ends_the_session_on_the_server(ui):
    sign_in(ui)
    old = ui.browser["cookie"]
    assert ui.send("POST", "/api/sign-out", {})[1]["user"] is None
    ui.browser["cookie"] = old
    assert ui.send("POST", "/api/acknowledge", ALARM)[0] == 401


def test_a_session_ends_5_minutes_after_the_last_acknowledgement(ui, clock):
    sign_in(ui)
    clock.t += 299
    ui.sub.handle_payload("medtech/alarms/state", message(alarm()))
    assert ui.send("POST", "/api/acknowledge", ALARM)[0] == 200
    clock.t += 299
    assert ui.send("GET", "/api/session")[1]["user"] == "nurse-01"
    clock.t += 1
    assert ui.send("GET", "/api/session")[1]["user"] is None


@pytest.mark.parametrize("user,pin", [("nurse-01", "000000"), ("nobody", "123456"), ("nurse-01", "")])
def test_a_wrong_code_or_pin_gives_the_same_answer(ui, user, pin):
    assert sign_in(ui, pin, user) == (403, {"error": "Wrong user code or PIN"})
    assert ui.browser["cookie"] == ""


@pytest.mark.parametrize("user,expected", [("nurse-01", 200), ("nobody", 403)])
def test_five_wrong_pins_lock_the_user_for_a_minute(ui, clock, user, expected):
    for _ in range(5):
        sign_in(ui, "000000", user)
    status, body = sign_in(ui, "123456", user)
    assert status == 403 and body["error"].startswith("Too many attempts")
    clock.t += 60
    assert sign_in(ui, "123456", user)[0] == expected


@pytest.mark.parametrize(
    "request_body",
    [{**ALARM, "alarm_id": "gone"}, {**ALARM, "patient_id": "B"}, {**ALARM, "patient_id": ["A"]}],
)
def test_an_alarm_that_is_not_on_screen_cannot_be_acknowledged(ui, request_body):
    sign_in(ui)
    assert ui.send("POST", "/api/acknowledge", request_body)[0] == 409
    ui.published.assert_not_called()


def test_no_request_while_it_cannot_be_confirmed(ui, clock):
    sign_in(ui)
    ui.sub._client.is_connected.return_value = False
    assert ui.send("POST", "/api/acknowledge", ALARM)[1]["error"] == "No connection to the alarm service"
    ui.sub._client.is_connected.return_value = True
    clock.t += 16  # edge went silent
    assert ui.send("POST", "/api/acknowledge", ALARM)[0] == 409
    ui.sub.handle_payload("medtech/alarms/state", message(alarm(state="ACTIVE_ACKED")))
    assert ui.send("POST", "/api/acknowledge", ALARM)[0] == 409
    ui.published.assert_not_called()


@pytest.mark.parametrize("path", ["/api/sign-in", "/api/acknowledge"])
@pytest.mark.parametrize("body", ["", "{", "[]", "{}", json.dumps({"user": "x" * 2000})])
def test_malformed_requests_are_refused(ui, path, body):
    assert ui.send("POST", path, body)[0] == 400


def test_a_form_from_another_site_is_refused(ui):
    sign_in(ui)
    assert ui.send("POST", "/api/acknowledge", json.dumps(ALARM), ctype="text/plain")[0] == 400
    ui.published.assert_not_called()


def test_missing_ack_schema_disables_acknowledging_only(ui, tmp_path):
    settings = Settings.from_env({"MEDTECH_ALARMS_SCHEMA_DIR": str(tmp_path)})
    assert entry._load_ack_contract(settings, "3.1.0") is None
    ui.sub._ack_contract = None
    sign_in(ui)
    assert ui.send("POST", "/api/acknowledge", ALARM)[0] == 409


@pytest.mark.parametrize("content", [None, "{", "[]", '{"nurse-01": "123456"}', "{}"])
def test_no_usable_users_file_means_nobody_can_sign_in(tmp_path, content):
    path = tmp_path / "users.json"
    if content is not None:
        path.write_text(content)
    sessions = Sessions(path)
    assert sessions.configured() is False
    with pytest.raises(SignInError, match="not set up"):
        sessions.sign_in("nurse-01", "123456")


def test_the_command_adds_users_without_storing_the_pin(tmp_path, monkeypatch):
    path = tmp_path / "users.json"
    monkeypatch.setattr(auth.getpass, "getpass", lambda _prompt: "123456")
    assert auth.main(["nurse-01", str(path)]) == auth.main(["nurse-02", str(path)]) == 0
    assert "123456" not in path.read_text() and path.stat().st_mode & 0o777 == 0o600
    sessions = Sessions(path)
    assert sessions.user(sessions.sign_in("nurse-01", "123456"))[0] == "nurse-01"
    assert sessions.sign_in("nurse-02", "123456")


@pytest.mark.parametrize("pins", [["12345"], ["abcdef"], ["123456", "654321"]])
def test_the_command_refuses_a_weak_or_mistyped_pin(tmp_path, monkeypatch, pins):
    answers = iter(pins)
    monkeypatch.setattr(auth.getpass, "getpass", lambda _prompt: next(answers))
    assert auth.main(["nurse-01", str(tmp_path / "users.json")]) == 1
    assert auth.main(["Jane Doe", str(tmp_path / "users.json")]) == 2
    assert not (tmp_path / "users.json").exists()
