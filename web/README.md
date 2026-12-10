# Qt-free clinician UI (prototype)

Option A from the Qt-replacement evaluation: a Python process subscribes to
`medtech/vitals/latest`, validates each payload against the pinned contract, and serves
a static page that receives state over Server-Sent Events. No compile step, and no Yocto
recipe that isn't already in `core-image-medtech`: python3, python3-paho-mqtt and
python3-jsonschema already ship for vitals-publisher.

```
mosquitto ──► clinician_ui.mqtt_client ──► contract (jsonschema, fail closed)
                                         └► state.DashboardState ──► server (/api/events SSE) ──► browser
                                                                └──► (Stage 2) LVGL front end on DRM
```

`state.DashboardState` has no transport code, so a Stage 2 LVGL panel renderer can be
driven from the same snapshots without touching the MQTT or contract code.

## Run

```bash
pip install "paho-mqtt>=1.6,<3" "jsonschema>=4"
cd web && MQTT_BROKER=<broker> UI_HTTP_BIND=0.0.0.0 python3 -m clinician_ui
# open http://<host>:8080
```

| Variable | Default | Notes |
|---|---|---|
| `MQTT_BROKER` / `MQTT_PORT` | `localhost` / `1883` | Same names as the Qt build |
| `MQTT_TOPIC_VITALS`, `MQTT_QOS` | `medtech/vitals/latest`, `1` | Subscribe only, never publishes |
| `DATA_STALE_TIMEOUT_MS` | `5000` | Honoured. The Qt build hardcodes 5 s in `VitalReading::isStale` |
| `MEDTECH_VITALS_SCHEMA` / `MEDTECH_CONTRACT_PIN` | pin lookup | Same resolution order as `src/utils/config.cpp` |
| `UI_HTTP_BIND` / `UI_HTTP_PORT` | `127.0.0.1` / `8080` | Deployments set `0.0.0.0` explicitly |

## Parity with the Qt UI

| Qt behaviour | Prototype |
|---|---|
| Status: Connecting / Connected / Stale Data / Telemetry Error | `state.py`, same strings |
| HR, BP, O2, Temp cards, quality, last update | Same, plus RR, sepsis stage, SIRS, qSOFA (exposed but unrendered in Qt) |
| Fail closed on schema violation, latched, red banner | `state.fail_closed`, stops processing and refuses to resubscribe |
| Reconnect with backoff | paho `reconnect_delay_set(1, 30)` |
| Platform E2E log markers | Same strings; asserted in `tests/test_mqtt_client.py` |

## Verify

```bash
cd web
black --check clinician_ui tests && flake8 clinician_ui tests --max-line-length=110
mypy clinician_ui --ignore-missing-imports && bandit -q -r clinician_ui -ll
pytest --cov=clinician_ui
```

`deploy/` holds the systemd unit, env file and a draft Yocto recipe for medtech-device-os.
