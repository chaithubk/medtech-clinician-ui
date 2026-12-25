import json
import logging
from types import SimpleNamespace
from unittest import mock

import pytest

from clinician_ui.config import Settings
from clinician_ui.mqtt_client import VitalsSubscriber
from clinician_ui.state import CONNECTED, CONNECTING, NO_DATA, DashboardState


def make(contract, clock):
    st = DashboardState(25000, clock=clock)
    sub = VitalsSubscriber(Settings.from_env({"MQTT_BROKER": "broker.test"}), contract, st)
    sub._client = mock.MagicMock()
    return sub, st


def test_start_uses_env_broker(contract, clock):
    sub, _ = make(contract, clock)
    sub.start()
    sub._client.connect_async.assert_called_once_with("broker.test", 1883, keepalive=60)
    sub._client.loop_start.assert_called_once()
    sub.stop()
    sub._client.loop_stop.assert_called_once()


def test_connect_subscribes_only(contract, clock):
    sub, st = make(contract, clock)
    client = mock.MagicMock()
    sub._on_connect(client, None, {}, 0)
    client.subscribe.assert_called_once_with("medtech/vitals/latest", qos=1)
    client.publish.assert_not_called()
    assert st.snapshot()["status"] == CONNECTED


def test_refused_connect_does_not_subscribe(contract, clock):
    sub, _ = make(contract, clock)
    client = mock.MagicMock()
    sub._on_connect(client, None, {}, 5)
    client.subscribe.assert_not_called()


def test_disconnect_sets_connecting(contract, clock):
    sub, st = make(contract, clock)
    sub._on_connect(mock.MagicMock(), None, {}, 0)
    sub._on_disconnect(None, None, 1)
    assert st.snapshot()["status"] == CONNECTING


def test_message_emits_platform_log_markers(contract, clock, raw, caplog):
    sub, st = make(contract, clock)
    caplog.set_level(logging.INFO)
    sub._on_message(None, None, SimpleNamespace(topic="medtech/vitals/latest", retain=False, payload=raw))
    text = caplog.text
    for marker in (
        "Payload received on 'medtech/vitals/latest'",
        "UIModel: vitals applied to data model",
        "UI model updated",
    ):
        assert marker in text
    assert st.snapshot()["vitals"]["hr"] == "112"


def test_out_of_range_payload_is_dropped_and_last_state_kept(contract, clock, vitals, raw, caplog):
    sub, st = make(contract, clock)
    sub._on_message(None, None, SimpleNamespace(topic="t", retain=False, payload=raw))
    good = st.snapshot()["vitals"]
    bad = dict(vitals, o2_sat=250)
    with caplog.at_level(logging.WARNING):
        sub._on_message(
            None, None, SimpleNamespace(topic="t", retain=False, payload=json.dumps(bad).encode())
        )
    snap = st.snapshot()
    assert snap["status"] == CONNECTED and not st.contract_failed
    assert snap["vitals"] == good
    assert "out-of-range" in caplog.text
    # The stream keeps working afterwards.
    sub._on_message(
        None, None, SimpleNamespace(topic="t", retain=False, payload=json.dumps(dict(vitals, hr=90)).encode())
    )
    assert st.snapshot()["vitals"]["hr"] == "90"


@pytest.mark.parametrize(
    "bad",
    [b"{not json", b"[]", b"\xff", b'{"version": "2.1.1"}', b'{"hr": NaN}', b'{"hr": -Infinity}'],
)
def test_bad_message_is_dropped_and_the_next_valid_one_is_shown(contract, clock, vitals, raw, bad):
    sub, st = make(contract, clock)
    sub._on_connect(mock.MagicMock(), None, {}, 0)
    sub._on_message(None, None, SimpleNamespace(topic="t", retain=False, payload=raw))
    before = st.snapshot()["vitals"]
    sub._on_message(None, None, SimpleNamespace(topic="t", retain=False, payload=bad))
    snap = st.snapshot()
    assert snap["global_error"].startswith("Telemetry error: Contract violation")
    assert snap["vitals"] == before and snap["status"] == CONNECTED

    after = json.dumps(dict(vitals, hr=150)).encode()
    sub._on_message(None, None, SimpleNamespace(topic="t", retain=False, payload=after))
    snap = st.snapshot()
    assert snap["global_error"] == "" and snap["vitals"]["hr"] == "150"


def test_nan_in_an_otherwise_valid_payload_is_rejected(contract, clock, vitals):
    sub, st = make(contract, clock)
    payload = json.dumps(dict(vitals, hr=float("nan"))).encode()
    sub._on_message(None, None, SimpleNamespace(topic="t", retain=False, payload=payload))
    snap = st.snapshot()
    assert snap["vitals"] is None and "non-finite number NaN" in snap["global_error"]


def test_only_bad_messages_end_in_no_data(contract, clock):
    """A producer that never sends a valid payload must not look Connected."""
    sub, st = make(contract, clock)
    sub._on_connect(mock.MagicMock(), None, {}, 0)
    sub._on_message(None, None, SimpleNamespace(topic="t", retain=False, payload=b"{}"))
    clock.t += 26
    st.tick()
    snap = st.snapshot()
    assert snap["status"] == NO_DATA and snap["global_error"]


def test_version_mismatch_is_dropped_without_failing_closed(clock, vitals):
    from clinician_ui.config import LOCAL_SCHEMA
    from clinician_ui.contract import VitalsContract

    pinned = VitalsContract(LOCAL_SCHEMA, "3.0.0")
    sub, st = make(pinned, clock)
    sub._on_message(
        None,
        None,
        SimpleNamespace(topic="t", retain=False, payload=json.dumps(dict(vitals, version="3.0.0")).encode()),
    )
    good = st.snapshot()["vitals"]
    sub._on_message(
        None,
        None,
        SimpleNamespace(topic="t", retain=False, payload=json.dumps(dict(vitals, version="2.9.0")).encode()),
    )
    assert not st.contract_failed and st.snapshot()["vitals"] == good
    assert pinned.version_rejections == 1
