"""Entry point: python3 -m clinician_ui"""

from __future__ import annotations

import logging
import os
import signal
import sys
import threading
import time
from types import FrameType
from typing import Optional, Tuple

from . import sd_notify
from .auth import Sessions
from .config import ALARM_ACK_SCHEMA, ALARM_STATE_SCHEMA, PREDICTION_SCHEMA, STATUS_SCHEMA, Settings
from .config import resolve_pin_versions
from .contract import (
    AlarmAckContract,
    AlarmStateContract,
    ContractError,
    PredictionContract,
    PredictionStatusContract,
    VitalsContract,
)
from .mqtt_client import VitalsSubscriber
from .server import DashboardServer
from .state import DashboardState

log = logging.getLogger("clinician_ui")

WATCHDOG_EVERY_S = 5.0


def _load_prediction_contracts(
    settings: Settings, state: DashboardState, pin_version: str
) -> Tuple[Optional[PredictionContract], Optional[PredictionStatusContract]]:
    """Missing prediction schemas disable predictions only; vitals keep running."""
    directory = settings.prediction_schema_dir
    try:
        prediction = PredictionContract(directory / PREDICTION_SCHEMA, pin_version)
        status = PredictionStatusContract(directory / STATUS_SCHEMA, pin_version)
    except ContractError as exc:
        state.predictions_unavailable(str(exc))
        return None, None
    log.info("Loaded prediction schemas from %s", directory)
    return prediction, status


def _load_alarm_contract(
    settings: Settings, state: DashboardState, pin_version: str
) -> Optional[AlarmStateContract]:
    """A missing alarm schema disables alarms only, and the screen says so."""
    try:
        return AlarmStateContract(settings.alarm_schema_dir / ALARM_STATE_SCHEMA, pin_version)
    except ContractError as exc:
        log.error("Alarms unavailable: %s", exc)
        state.alarms_unavailable("Alarm schema is not installed")
        return None


def _load_ack_contract(settings: Settings, pin_version: str) -> Optional[AlarmAckContract]:
    """A missing schema disables acknowledging only; alarms are still shown."""
    try:
        return AlarmAckContract(settings.alarm_schema_dir / ALARM_ACK_SCHEMA, pin_version)
    except ContractError as exc:
        log.error("Alarms cannot be acknowledged: %s", exc)
        return None


def _ping_watchdog(server: DashboardServer, subscriber: Optional[VitalsSubscriber]) -> None:
    """Tell systemd that the dashboard works. It restarts the service when this stops.

    A lost broker or a silent edge is not reported: a restart cures neither, and the screen
    says so itself.
    """
    if subscriber is not None and not subscriber.is_alive():
        log.error("The MQTT thread has died, waiting for the watchdog to restart the service")
    elif not server.answers():
        log.error("The dashboard does not answer, waiting for the watchdog to restart the service")
    else:
        sd_notify.watchdog()


def main() -> int:
    logging.basicConfig(
        level=os.environ.get("LOGLEVEL", "INFO").upper(),
        format="[%(asctime)s] [%(levelname)s] %(message)s",
        stream=sys.stdout,
    )
    started = time.monotonic()
    settings = Settings.from_env()
    log.info("Starting MedTech Clinician UI (web) — broker %s:%d", settings.mqtt_broker, settings.mqtt_port)

    state = DashboardState(settings.stale_timeout_ms)
    server = DashboardServer((settings.http_bind, settings.http_port), state, Sessions(settings.users_file))
    threading.Thread(target=server.serve_forever, name="http", daemon=True).start()
    log.info("Dashboard serving on http://%s:%d", settings.http_bind, settings.http_port)

    subscriber: Optional[VitalsSubscriber] = None
    try:
        try:
            pins = resolve_pin_versions(os.environ)
        except (OSError, ValueError) as exc:
            raise ContractError(f"Cannot resolve pinned contract version: {exc}") from exc
        contract = VitalsContract(settings.schema_path, pins["vitals"])
        log.info("Loaded vitals schema from %s", settings.schema_path)
        prediction_contract, status_contract = _load_prediction_contracts(
            settings, state, pins["predictions"]
        )
        alarm_contract = _load_alarm_contract(settings, state, pins["vitals"])
        subscriber = VitalsSubscriber(
            settings,
            contract,
            state,
            prediction_contract,
            status_contract,
            alarm_contract,
            _load_ack_contract(settings, pins["vitals"]),
        )
        server.acknowledge = subscriber.acknowledge
        subscriber.start()
    except ContractError as exc:
        state.fail_closed(str(exc))
    log.info("Startup complete in %.0f ms", (time.monotonic() - started) * 1000)

    stop = threading.Event()

    def on_signal(signum: int, _frame: Optional[FrameType]) -> None:
        log.info("Received signal %d — initiating clean shutdown", signum)
        stop.set()

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)

    interval = settings.status_interval_ms / 1000.0
    ticks = 0
    pinged = time.monotonic()
    sd_notify.ready()
    while not stop.wait(interval):
        state.tick()
        ticks += 1
        if time.monotonic() - pinged >= WATCHDOG_EVERY_S:
            pinged = time.monotonic()
            _ping_watchdog(server, subscriber)
        if ticks % 30 == 0:
            snap = state.snapshot()
            log.info("Dashboard running — status: %s, last update: %ss ago", snap["status"], snap["age_s"])

    sd_notify.stopping()
    if subscriber is not None:
        subscriber.stop()
    server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
