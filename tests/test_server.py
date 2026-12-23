import http.client
import json
import threading

import pytest

from clinician_ui.server import DashboardServer
from clinician_ui.state import DashboardState


@pytest.fixture
def server(clock):
    srv = DashboardServer(("127.0.0.1", 0), DashboardState(25000, clock=clock))
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def get(srv, path):
    conn = http.client.HTTPConnection(*srv.server_address, timeout=5)
    conn.request("GET", path)
    resp = conn.getresponse()
    return resp, resp.read()


@pytest.mark.parametrize(
    "path,ctype", [("/", "text/html"), ("/app.js", "text/javascript"), ("/style.css", "text/css")]
)
def test_static_assets(server, path, ctype):
    resp, body = get(server, path)
    assert resp.status == 200 and resp.getheader("Content-Type").startswith(ctype) and body


@pytest.mark.parametrize("path", ["/../__init__.py", "/%2e%2e/server.py", "/nope.html", "/server.py"])
def test_no_traversal_or_unknown_files(server, path):
    assert get(server, path)[0].status == 404


def test_state_and_health(server):
    resp, body = get(server, "/api/state")
    assert resp.status == 200 and json.loads(body)["status"] == "Connecting..."


def test_healthz_reports_the_stream_but_stays_live_without_one(server, clock, vitals):
    resp, body = get(server, "/healthz")
    assert resp.status == 200
    assert json.loads(body) == {"ok": True, "stream": "Connecting...", "age_s": None}
    server.state.on_connected()
    server.state.on_vitals(vitals)
    clock.t += 26
    server.state.tick()
    resp, body = get(server, "/healthz")
    assert resp.status == 200
    assert json.loads(body) == {"ok": True, "stream": "Stale Data", "age_s": 26}


def test_healthz_fails_when_the_contract_cannot_be_loaded(server):
    server.state.fail_closed("no schema")
    resp, body = get(server, "/healthz")
    assert resp.status == 503
    assert json.loads(body)["ok"] is False and json.loads(body)["stream"] == "Telemetry Error"


def test_sse_pushes_initial_and_updates(server, vitals):
    conn = http.client.HTTPConnection(*server.server_address, timeout=5)
    conn.request("GET", "/api/events")
    resp = conn.getresponse()
    assert resp.getheader("Content-Type") == "text/event-stream"

    def next_event():
        data = None
        while True:
            line = resp.fp.readline().decode().rstrip("\n")
            if line.startswith("data: "):
                data = json.loads(line[6:])
            elif line == "" and data is not None:
                return data

    assert next_event()["status"] == "Connecting..."
    server.state.on_connected()
    server.state.on_vitals(vitals)
    assert next_event()["status"] == "Connected"
    assert next_event()["vitals"]["bp"] == "98/61"
    conn.close()
