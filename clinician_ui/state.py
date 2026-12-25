"""Display-agnostic dashboard state. Any front end (web page now, LVGL later) renders snapshots."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

log = logging.getLogger("clinician_ui.state")

CONNECTING = "Connecting..."
CONNECTED = "Connected"
STALE = "Stale Data"
NO_DATA = "No Data"
TELEMETRY_ERROR = "Telemetry Error"

# Edge repeats the alarm state every 5 s; three missed messages mean nobody is watching.
ALARM_TIMEOUT_S = 15.0
PRIORITY_ORDER = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
CONDITION_LABELS = {
    "SEPSIS_RISK_HIGH": "Sepsis risk high",
    "HR_LOW": "Heart rate low",
    "HR_HIGH": "Heart rate high",
    "RR_LOW": "Breathing rate low",
    "RR_HIGH": "Breathing rate high",
    "SPO2_LOW": "Oxygen level low",
    "BP_SYS_LOW": "Blood pressure low",
    "BP_SYS_HIGH": "Blood pressure high",
    "TEMP_HIGH": "Temperature high",
    "VITALS_STALE": "No new vitals",
    "VITALS_REJECTED": "Vitals cannot be read",
    "ANALYTICS_DEGRADED": "Sepsis scoring not working",
}

Listener = Callable[[Dict[str, Any]], None]


def _num(value: Any, digits: int) -> str:
    return f"{float(value):.{digits}f}"


class DashboardState:
    """Thread-safe state machine mirroring the Qt UIModel/DashboardWindow behaviour.

    Staleness is measured from local receive time on a monotonic clock, so publisher clock
    skew cannot mark live data stale. The Qt build compared payload timestamps to a hardcoded
    5 s instead of DATA_STALE_TIMEOUT_MS.
    """

    def __init__(self, stale_timeout_ms: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._lock = threading.Lock()
        self._listeners: List[Listener] = []
        self._clock = clock
        self._stale_timeout_s = stale_timeout_ms / 1000.0
        self._status = CONNECTING
        self._vitals: Optional[Dict[str, Any]] = None
        self._received_at: Optional[float] = None
        self._global_error = ""
        self._failed = False
        self._connected_at: Optional[float] = None
        self._seq = 0
        # Predictions are advisory: their failures never touch the vitals path.
        self._prediction: Optional[Dict[str, Any]] = None
        self._prediction_at: Optional[float] = None
        self._model_status: Optional[str] = None
        self._prediction_error = ""
        # Written only by edge. This class shows alarms and decides nothing about them.
        self._alarms: List[Dict[str, Any]] = []
        self._alarms_at: Optional[float] = None
        self._alarms_reason = "Waiting for the alarm service"

    # ── subscriptions ────────────────────────────────────────────────────
    def subscribe(self, listener: Listener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def unsubscribe(self, listener: Listener) -> None:
        with self._lock:
            if listener in self._listeners:
                self._listeners.remove(listener)

    # ── transitions ──────────────────────────────────────────────────────
    @property
    def contract_failed(self) -> bool:
        return self._failed

    def on_connected(self) -> None:
        def apply() -> bool:
            self._connected_at = self._clock()
            # A reconnect does not make the reading on screen any fresher.
            return self._set_status(STALE if self._vitals_expired() else CONNECTED)

        self._mutate(apply, guard_failed=True)

    def on_disconnected(self) -> None:
        self._mutate(lambda: self._set_status(CONNECTING), guard_failed=True)

    def on_vitals(self, vitals: Dict[str, Any]) -> None:
        def apply() -> bool:
            self._vitals = vitals
            self._received_at = self._clock()
            self._global_error = ""
            log.info("UIModel: vitals applied to data model (timestamp=%s)", vitals.get("timestamp"))
            if self._status in (STALE, NO_DATA, CONNECTING):
                self._status = CONNECTED
            return True

        self._mutate(apply, guard_failed=True)

    def on_vitals_rejected(self, reason: str) -> None:
        """Show why a payload was dropped until the next valid one arrives.

        The last valid vitals stay on screen and the stale timer keeps running, so
        one bad message cannot hide the patient and a broken producer turns stale.
        """

        def apply() -> bool:
            error = f"Telemetry error: {reason}"
            if self._global_error == error:
                return False
            self._global_error = error
            return True

        self._mutate(apply, guard_failed=True)

    def on_prediction(self, prediction: Dict[str, Any]) -> None:
        def apply() -> bool:
            self._prediction = prediction
            self._prediction_at = self._clock()
            self._prediction_error = ""
            log.info(
                "UIModel: prediction applied (risk=%s level=%s)",
                prediction.get("risk_score"),
                prediction.get("risk_level"),
            )
            return True

        self._mutate(apply, guard_failed=False)

    def on_prediction_status(self, status: Dict[str, Any]) -> None:
        def apply() -> bool:
            self._model_status = status.get("status")
            if self._model_status == "degraded":
                # Never keep showing a score the edge has stopped standing behind.
                self._prediction = None
                self._prediction_at = None
            return True

        self._mutate(apply, guard_failed=False)

    def predictions_unavailable(self, reason: str) -> None:
        def apply() -> bool:
            log.error("Predictions unavailable: %s", reason)
            self._prediction = None
            self._prediction_at = None
            self._prediction_error = reason
            return True

        self._mutate(apply, guard_failed=False)

    def on_alarm_state(self, payload: Dict[str, Any], retained: bool = False) -> None:
        """Replace the alarm list with edge's latest full list.

        A retained message can be hours old. Its alarms are shown, but only a live
        message proves that edge is watching.
        """

        def apply() -> bool:
            self._alarms = payload["alarms"]
            if not retained:
                self._alarms_at = self._clock()
                self._alarms_reason = ""
            return True

        self._mutate(apply, guard_failed=False)

    def can_acknowledge(self, alarm_id: str, patient_id: Optional[str]) -> bool:
        """Whether this alarm, for this patient, is on a live list and still unacknowledged."""
        with self._lock:
            return self._alarms_live() and any(
                (a["alarm_id"], a["patient_id"]) == (alarm_id, patient_id) and a["state"] != "ACTIVE_ACKED"
                for a in self._alarms
            )

    def alarms_unavailable(self, reason: str) -> None:
        """Keep the last known alarms on screen, marked as no longer monitored."""

        def apply() -> bool:
            self._alarms_at = None
            self._alarms_reason = reason
            return True

        self._mutate(apply, guard_failed=False)

    def fail_closed(self, reason: str) -> None:
        """Latch the error state. Only for start-up faults such as an unusable schema."""

        def apply() -> bool:
            log.error("Hard-failing vitals stream: %s", reason)
            self._failed = True
            self._status = TELEMETRY_ERROR
            self._global_error = f"Telemetry error: {reason}"
            return True

        self._mutate(apply, guard_failed=True)

    def tick(self) -> None:
        """Periodic stale check; call every STATUS_UPDATE_INTERVAL_MS."""

        def apply() -> bool:
            if self._status != CONNECTED:
                return False
            if self._received_at is None:
                if self._connected_at is None or self._clock() - self._connected_at <= self._stale_timeout_s:
                    return False
                log.warning("No vital data for %.0f s since connecting", self._stale_timeout_s)
                return self._set_status(NO_DATA)
            if self._vitals_expired():
                log.warning("Vital data is stale (>%.0f s without update)", self._stale_timeout_s)
                self._status = STALE
                return True
            return False

        self._mutate(apply, guard_failed=True)

        def expire_prediction() -> bool:
            if self._prediction_at is None:
                return False
            if self._clock() - self._prediction_at <= self._stale_timeout_s:
                return False
            log.warning("Prediction is stale (>%.0f s without update)", self._stale_timeout_s)
            self._prediction = None
            self._prediction_at = None
            return True

        self._mutate(expire_prediction, guard_failed=False)

        def expire_alarms() -> bool:
            if self._alarms_at is None or self._clock() - self._alarms_at <= ALARM_TIMEOUT_S:
                return False
            log.warning("No alarm state for %.0f s", ALARM_TIMEOUT_S)
            self._alarms_at = None
            self._alarms_reason = "No message from the alarm service"
            return True

        self._mutate(expire_alarms, guard_failed=False)

    # ── rendering ────────────────────────────────────────────────────────
    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return self._snapshot_locked()

    def _snapshot_locked(self) -> Dict[str, Any]:
        v = self._vitals
        age_s = None if self._received_at is None else int(self._clock() - self._received_at)
        snap: Dict[str, Any] = {
            "seq": self._seq,
            "status": self._status,
            "global_error": self._global_error,
            "age_s": age_s,
            "stale_after_s": self._stale_timeout_s,
            "vitals": None,
            "prediction": self._prediction_snapshot(),
            "alarms": self._alarms_snapshot(),
        }
        if v is not None:
            snap["vitals"] = {
                "patient_id": v["patient_id"],
                "hr": _num(v["hr"], 0),
                "bp": f"{_num(v['bp_sys'], 0)}/{_num(v['bp_dia'], 0)}",
                "o2": _num(v["o2_sat"], 0),
                "temp": _num(v["temperature"], 1),
                "rr": _num(v["respiratory_rate"], 0),
                "quality": v.get("quality", ""),
                "sepsis_stage": v.get("sepsis_stage", ""),
                "sirs": v.get("sirs_score"),
                "qsofa": v.get("qsofa_score"),
                "scenario": v.get("scenario", ""),
                "timestamp": v.get("timestamp"),
            }
        return snap

    def _prediction_snapshot(self) -> Dict[str, Any]:
        """Risk is shown only while fresh, contract-valid, not degraded and for the shown patient."""
        reason = ""
        p = self._prediction
        if self._prediction_error:
            reason = self._prediction_error
        elif self._model_status == "degraded":
            reason = "Model degraded"
        elif p is None or self._prediction_at is None:
            reason = "Awaiting prediction"
        elif self._clock() - self._prediction_at > self._stale_timeout_s:
            reason = "Prediction stale"
        elif self._vitals is None:
            reason = "Awaiting vitals"
        elif p["patient_id"] != self._vitals["patient_id"]:
            reason = "Awaiting prediction for this patient"
        if reason or p is None or self._prediction_at is None:
            return {"available": False, "reason": reason}
        return {
            "available": True,
            "reason": "",
            "risk": _num(p["risk_score"], 0),
            "level": p["risk_level"],
            "age_s": int(self._clock() - self._prediction_at),
            "timestamp": p.get("timestamp_ms"),
        }

    def _alarms_snapshot(self) -> Dict[str, Any]:
        """Most urgent first; within a priority, unacknowledged before acknowledged."""

        def urgency(alarm: Dict[str, Any]) -> Tuple[int, bool, int]:
            acknowledged = alarm["state"] == "ACTIVE_ACKED"
            return PRIORITY_ORDER[alarm["priority"]], acknowledged, alarm["raised_at_ms"]

        age = None if self._alarms_at is None else self._clock() - self._alarms_at
        return {
            "available": self._alarms_live(),
            "reason": self._alarms_reason,
            "age_s": age,
            "timeout_s": ALARM_TIMEOUT_S,
            "items": [
                {
                    "alarm_id": a["alarm_id"],
                    # An unknown condition is still an alarm: show its code.
                    "label": CONDITION_LABELS.get(a["condition"], a["condition"].replace("_", " ")),
                    "priority": a["priority"],
                    "technical": a["kind"] == "technical",
                    "state": a["state"],
                    "patient_id": a["patient_id"],
                    "raised_at_ms": a["raised_at_ms"],
                }
                for a in sorted(self._alarms, key=urgency)
            ],
        }

    def health(self) -> Dict[str, Any]:
        """``ok`` is about this process; ``stream`` says whether data is flowing.

        Only a latched start-up fault is unhealthy. A missing broker or publisher is
        not cured by restarting the UI, so it must not fail the liveness probe.
        """
        with self._lock:
            snap = self._snapshot_locked()
            return {"ok": not self._failed, "stream": snap["status"], "age_s": snap["age_s"]}

    # ── internals ────────────────────────────────────────────────────────
    def _alarms_live(self) -> bool:
        return self._alarms_at is not None and self._clock() - self._alarms_at <= ALARM_TIMEOUT_S

    def _vitals_expired(self) -> bool:
        return self._received_at is not None and self._clock() - self._received_at > self._stale_timeout_s

    def _set_status(self, status: str) -> bool:
        if self._status == status:
            return False
        self._status = status
        return True

    def _mutate(self, fn: Callable[[], bool], guard_failed: bool) -> None:
        with self._lock:
            if guard_failed and self._failed:
                return
            if not fn():
                return
            self._seq += 1
            snap = self._snapshot_locked()
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(snap)
            except Exception:  # a broken client must never stop the data path
                log.exception("State listener failed")
