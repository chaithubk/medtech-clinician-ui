# MedTech Clinician UI

> Educational project for learning and practising systems engineering, built on public standards with synthetic data only. Not a clinical device.

Bedside clinician dashboard. A Python service subscribes to `medtech/vitals/latest`, validates
every payload against the pinned telemetry contract, and pushes display state to a static web
page over Server-Sent Events. No GUI toolkit, no compile step: on the device image it needs only
`python3`, `python3-paho-mqtt` and `python3-fastjsonschema`.

```
mosquitto ──► clinician_ui.mqtt_client ──► contract (fastjsonschema, fail closed)
                                         └► state.DashboardState ──► server (/api/events SSE) ──► browser
                                                                └──► (Stage 2) LVGL panel on DRM
```

`state.DashboardState` holds no transport or rendering code, so a local-panel front end
(LVGL on DRM) can consume the same snapshots.

## Run locally

```bash
pip install -e '.[dev]'
export MEDTECH_CONTRACTS_DIR="$(python3 scripts/contract_schemas.py)"   # message schemas, downloaded once
mosquitto -d                                    # or point MQTT_BROKER at an existing broker
MQTT_BROKER=localhost UI_HTTP_BIND=0.0.0.0 python3 -m clinician_ui
# open http://localhost:8080
```

Send a test reading (any payload that satisfies the pinned vitals schema):

```bash
mosquitto_pub -t medtech/vitals/latest -f tests/fixtures/vitals.json
```

On the device, systemd starts `medtech-clinician-ui.service`, which serves the
dashboard on port 8080. In QEMU, forward a host port to guest 8080 and open it from the host.

## Endpoints

| Path | Purpose |
|---|---|
| `/` | Dashboard page (vanilla JS, works offline) |
| `/api/state` | Current snapshot as JSON |
| `/api/events` | Server-Sent Events stream of snapshots, 15 s heartbeat |
| `/healthz` | Liveness probe used by the container `HEALTHCHECK`. `ok` is false (HTTP 503) only if the contract could not be loaded; `stream` and `age_s` report whether vitals are arriving |

## Checks

```bash
bash tools/check_ci.sh   # formatting, lint, types, secrets, security scan, tests (80% coverage gate)
```

## More documentation

| Topic | Where |
|---|---|
| MQTT payload fields, schema lookup, example payload | [docs/payload-contract.md](docs/payload-contract.md) |
| Settings and dashboard states | [docs/configuration.md](docs/configuration.md) |
| Project layout and CI details | [docs/project-structure.md](docs/project-structure.md) |
| Why the UI moved from Qt to web | [docs/design/adr-001-ui-migration-qt-to-web.md](docs/design/adr-001-ui-migration-qt-to-web.md) |

## License

Apache 2.0. See [LICENSE](LICENSE).
