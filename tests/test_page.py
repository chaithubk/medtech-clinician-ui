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
