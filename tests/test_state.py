from clinician_ui.state import CONNECTED, CONNECTING, STALE, TELEMETRY_ERROR, DashboardState


def make(clock):
    return DashboardState(stale_timeout_ms=25000, clock=clock)


def test_initial_snapshot(clock):
    snap = make(clock).snapshot()
    assert snap["status"] == CONNECTING and snap["vitals"] is None and snap["age_s"] is None


def test_vitals_formatting_matches_qt(clock, vitals):
    st = make(clock)
    st.on_connected()
    st.on_vitals(vitals)
    v = st.snapshot()["vitals"]
    assert (v["hr"], v["bp"], v["o2"], v["temp"], v["rr"]) == ("112", "98/61", "93", "38.7", "24")
    assert (v["sirs"], v["qsofa"], v["sepsis_stage"]) == (3, 1, "sirs")


def _prediction(patient_id):
    return {"patient_id": patient_id, "risk_score": 3.0, "risk_level": "LOW", "timestamp_ms": 1}


def test_risk_is_shown_only_for_the_patient_on_screen(clock, vitals):
    st = make(clock)
    st.on_prediction(_prediction("A"))
    assert st.snapshot()["prediction"] == {"available": False, "reason": "Awaiting vitals"}
    st.on_vitals(dict(vitals, patient_id="A"))
    snap = st.snapshot()
    assert snap["vitals"]["patient_id"] == "A" and snap["prediction"]["risk"] == "3"
    st.on_vitals(dict(vitals, patient_id="B"))
    assert st.snapshot()["prediction"] == {
        "available": False,
        "reason": "Awaiting prediction for this patient",
    }
    st.on_prediction(_prediction("B"))
    assert st.snapshot()["prediction"]["available"] is True


def test_stale_uses_configured_timeout_and_recovers(clock, vitals):
    st = make(clock)
    st.on_connected()
    st.on_vitals(vitals)
    clock.t += 24
    st.tick()
    assert st.snapshot()["status"] == CONNECTED
    clock.t += 2
    st.tick()
    assert st.snapshot()["status"] == STALE
    st.on_vitals(vitals)
    assert st.snapshot()["status"] == CONNECTED


def test_reconnect_does_not_make_old_data_look_live(clock, vitals):
    st = make(clock)
    st.on_connected()
    st.on_vitals(vitals)
    st.on_disconnected()
    clock.t += 26
    st.on_connected()
    assert st.snapshot()["status"] == STALE


def test_tick_without_data_is_noop(clock):
    st = make(clock)
    st.tick()
    assert st.snapshot()["seq"] == 0


def test_fail_closed_is_latched(clock, vitals):
    st = make(clock)
    st.fail_closed("bad payload")
    st.on_connected()
    st.on_vitals(vitals)
    snap = st.snapshot()
    assert snap["status"] == TELEMETRY_ERROR
    assert snap["global_error"] == "Telemetry error: bad payload"
    assert snap["vitals"] is None and st.contract_failed


def test_listeners_notified_once_per_change(clock, vitals):
    st = make(clock)
    seen = []
    st.subscribe(seen.append)
    st.on_connected()
    st.on_connected()  # no change, no event
    st.on_vitals(vitals)
    st.unsubscribe(seen.append)
    st.on_disconnected()
    assert [s["status"] for s in seen] == [CONNECTED, CONNECTED]
    assert seen[1]["seq"] == 2


def test_broken_listener_does_not_break_data_path(clock, vitals):
    st = make(clock)

    def boom(_):
        raise RuntimeError("client gone")

    st.subscribe(boom)
    st.on_vitals(vitals)
    assert st.snapshot()["vitals"] is not None
