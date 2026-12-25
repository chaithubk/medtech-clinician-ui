"""systemd restarts the dashboard when it hangs, and only then."""

import http.client
import os
import signal
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from clinician_ui import __main__ as entry
from clinician_ui import sd_notify
from clinician_ui.config import Settings
from clinician_ui.mqtt_client import VitalsSubscriber
from clinician_ui.server import DashboardServer
from clinician_ui.state import DashboardState


@pytest.fixture
def systemd(tmp_path, monkeypatch):
    path = str(tmp_path / "notify")
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        sock.bind(path)
        sock.settimeout(15)
        monkeypatch.setenv("NOTIFY_SOCKET", path)
        yield sock


@pytest.fixture
def running(contract, clock):
    """A dashboard whose broker does not exist, so the MQTT thread keeps retrying."""
    state = DashboardState(25000, clock=clock)
    server = DashboardServer(("127.0.0.1", 0), state)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    subscriber = VitalsSubscriber(Settings.from_env({"MQTT_PORT": "1"}), contract, state)
    subscriber.start()
    yield server, subscriber
    subscriber.stop()
    server.shutdown()
    server.server_close()


def pinged(running, systemd):
    entry._ping_watchdog(*running)
    systemd.setblocking(False)
    try:
        return systemd.recv(64) == b"WATCHDOG=1"
    except BlockingIOError:
        return False


def test_a_lost_broker_does_not_cause_a_restart(running, systemd):
    assert pinged(running, systemd)


def test_a_configuration_error_does_not_cause_a_restart(running, systemd):
    running[0].state.fail_closed("no schema")
    assert pinged((running[0], None), systemd)


def test_a_dead_mqtt_thread_stops_the_ping(running, systemd):
    running[1].stop()
    assert not pinged(running, systemd)


def test_a_hung_dashboard_stops_the_ping(running, systemd, monkeypatch):
    connect = http.client.HTTPConnection
    monkeypatch.setattr(
        "clinician_ui.server.http.client.HTTPConnection",
        lambda host, port, timeout: connect(host, port, timeout=0.2),
    )
    with running[0].state._lock:
        assert not pinged(running, systemd)
    assert pinged(running, systemd)


def test_notify_does_nothing_outside_systemd(monkeypatch):
    monkeypatch.delenv("NOTIFY_SOCKET", raising=False)
    assert sd_notify.ready() is False
    monkeypatch.setenv("NOTIFY_SOCKET", "/nonexistent/notify")
    assert sd_notify.watchdog() is False


def test_the_service_reports_ready_then_pings_then_stopping(systemd):
    env = {**os.environ, "MQTT_PORT": "1", "UI_HTTP_PORT": "0", "STATUS_UPDATE_INTERVAL_MS": "100"}
    root = Path(__file__).resolve().parents[1]
    with subprocess.Popen([sys.executable, "-m", "clinician_ui"], cwd=root, env=env) as process:
        try:
            assert systemd.recv(64) == b"READY=1"
            assert systemd.recv(64) == b"WATCHDOG=1"
            process.send_signal(signal.SIGTERM)
            assert systemd.recv(64) == b"STOPPING=1"
            assert process.wait(10) == 0
        finally:
            process.kill()
