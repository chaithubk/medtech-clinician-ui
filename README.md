# MedTech Clinician UI

> **Disclaimer.** Personal, independent, educational project built on public standards (IEC 60601-1-8, HL7 FHIR, MQTT, Yocto, PhysioNet 2019, Synthea). It uses synthetic data only, was built on personal time and equipment, is not a clinical device, and is not affiliated with any employer.

Bedside clinician dashboard. A Python service subscribes to `medtech/vitals/latest`, validates
every payload against the pinned telemetry contract, and pushes display state to a static web
page over Server-Sent Events. No GUI toolkit, no compile step: on the device image it needs only
`python3`, `python3-paho-mqtt` and `python3-fastjsonschema`.

```
mosquitto ──► clinician_ui.mqtt_client ──► contract (fastjsonschema, fail closed)
                                         └► state.DashboardState ──► server (/api/events SSE) ──► browser
                                                                └──► (Stage 2) LVGL panel on DRM
```

`state.DashboardState` holds no transport or rendering code, so a local-panel front end for the
i.MX8MP (LVGL on DRM) can consume the same snapshots.

## Run locally

```bash
pip install -e '.[dev]'
mosquitto -d                                    # or point MQTT_BROKER at an existing broker
MQTT_BROKER=localhost UI_HTTP_BIND=0.0.0.0 python3 -m clinician_ui
# open http://localhost:8080
```

Send a test reading (any payload that satisfies `contracts/schemas/vitals/vitals.schema.json`):

```bash
mosquitto_pub -t medtech/vitals/latest -f tests/fixtures/vitals.json
```

On the device (QEMU or i.MX8MP) systemd starts `medtech-clinician-ui.service`, which serves the
dashboard on port 8080. In QEMU, forward a host port to guest 8080 and open it from the host.

## Endpoints

| Path | Purpose |
|---|---|
| `/` | Dashboard page (vanilla JS, works offline) |
| `/api/state` | Current snapshot as JSON |
| `/api/events` | Server-Sent Events stream of snapshots, 15 s heartbeat |
| `/healthz` | Liveness probe used by the container `HEALTHCHECK` |

## MQTT Payload Contract

The app subscribes to `medtech/vitals/latest` (`MQTT_TOPIC_VITALS`), plus `medtech/predictions/sepsis` and `medtech/predictions/status` for the advisory sepsis risk line. Risk is shown only while it is fresh, contract-valid and the edge model is not degraded; a prediction failure never affects the vitals display.

**Contract source of truth:** [chaithubk/medtech-telemetry-contract](https://github.com/chaithubk/medtech-telemetry-contract)  
**Structured pin metadata:** [`contracts/contract-pin.json`](contracts/contract-pin.json)  
**Vendored schema (canonical path):** [`contracts/schemas/vitals/vitals.schema.json`](contracts/schemas/vitals/vitals.schema.json)

The pin metadata includes canonical orchestration keys used by the platform:
- `contract_repo`
- `tag`
- `commit_sha`
- `schema_path`
- `local_schema`
- `compatibility.classification`

Update workflow: modify the vendored schema and `contracts/contract-pin.json` together,
then run `tools/check_ci.sh`. See `contracts/README.md` for the full procedure.

Runtime schema path resolution:
- `MEDTECH_VITALS_SCHEMA` (if set)
- else `consumer.runtime_schema_path` from `MEDTECH_CONTRACT_PIN` (default `/usr/share/medtech/contracts/contract-pin.json`)
- fallback: `/usr/share/medtech/contracts/schemas/vitals/vitals.schema.json`

The dashboard loads the runtime schema at startup and then validates every
incoming payload against it. If schema loading fails, or if any payload violates
the contract, the vitals stream fails closed and a persistent global telemetry
error banner is shown.

| Field | Type | Description |
|-------|------|-------------|
| `version` | string | Contract version in semver format (for example `"2.1.1"`) |
| `patient_id` | string | Patient or simulated-patient record ID |
| `scenario` | string | `"healthy"` \| `"sepsis"` \| `"critical"` |
| `scenario_stage` | string | `"healthy"` \| `"pre_sepsis"` \| `"sepsis_onset"` \| `"sepsis"` \| `"septic_shock"` |
| `timestamp` | integer | Unix epoch in **milliseconds** |
| `hr` | float | Heart rate (bpm) |
| `bp_sys` | float | Systolic blood pressure (mmHg) |
| `bp_dia` | float | Diastolic blood pressure (mmHg) |
| `o2_sat` | float | SpO₂ (%) |
| `temperature` | float | Body temperature (°C) |
| `respiratory_rate` | float | Respiratory rate (breaths/min) |
| `wbc` | float | White blood cell count (10³/µL) |
| `lactate` | float | Blood lactate (mmol/L) |
| `creatinine` | float | Serum creatinine (mg/dL) |
| `altered_mentation` | boolean | `true` when altered mental status is present |
| `sirs_score` | integer | SIRS score (0–4) |
| `qsofa_score` | integer | qSOFA score (0–3) |
| `sepsis_stage` | string | `"none"` \| `"sirs"` \| `"sepsis"` \| `"septic_shock"` |
| `sepsis_onset_ts` | integer \| null | Sepsis onset timestamp (ms epoch), or `null` if not yet detected |
| `quality` | string | Signal quality: e.g. `"good"`, `"degraded"`, `"poor"` |
| `source` | string | Data source label (e.g. `"synthea-simulator"`) |

> **Note:** Use `$(date +%s%3N)` for the timestamp to avoid the **"Stale Data"** warning, which triggers when data is older than 5 seconds.

### Example v2.1.1 payload

```sh
mosquitto_pub -h localhost -t "medtech/vitals/latest" \
  -m "{\"version\":\"2.1.1\",\"patient_id\":\"P001\",\"scenario\":\"healthy\",\
\"scenario_stage\":\"healthy\",\"timestamp\":$(date +%s%3N),\
\"hr\":72.5,\"bp_sys\":120.0,\"bp_dia\":80.0,\"o2_sat\":98.5,\
\"temperature\":36.8,\"respiratory_rate\":14.0,\"wbc\":7.5,\
\"lactate\":0.8,\"creatinine\":0.9,\"altered_mentation\":false,\
\"sirs_score\":0,\"qsofa_score\":0,\
\"sepsis_stage\":\"none\",\"sepsis_onset_ts\":null,\
\"quality\":\"good\",\"source\":\"test-simulator\"}"
```

---


## Configuration

| Variable | Default | Description |
|---|---|---|
| `MQTT_BROKER` | `localhost` | MQTT broker hostname |
| `MQTT_PORT` | `1883` | MQTT broker port |
| `MQTT_TOPIC_VITALS` | `medtech/vitals/latest` | Topic to subscribe to (subscribe only, never publishes) |
| `MQTT_TOPIC_PREDICTIONS` | `medtech/predictions/sepsis` | Sepsis prediction topic |
| `MQTT_TOPIC_STATUS` | `medtech/predictions/status` | Retained edge model status topic |
| `MEDTECH_PREDICTIONS_SCHEMA_DIR` | first of `/usr/share/medtech/contracts/predictions`, `/usr/share/medtech/contracts/schemas/predictions`, `contracts/schemas/predictions` | Directory holding the two prediction schemas |
| `MQTT_QOS` | `1` | MQTT QoS level |
| `STATUS_UPDATE_INTERVAL_MS` | `1000` | Stale-check interval |
| `DATA_STALE_TIMEOUT_MS` | `5000` | Time without a reading before "Stale Data"; must exceed the publisher interval |
| `MEDTECH_VITALS_SCHEMA` | from contract pin | Runtime schema path |
| `MEDTECH_CONTRACT_PIN` | `/usr/share/medtech/contracts/contract-pin.json` | Contract pin used to locate the schema |
| `UI_HTTP_BIND` | `127.0.0.1` | HTTP bind address; deployments set `0.0.0.0` |
| `UI_HTTP_PORT` | `8080` | HTTP port |
| `LOGLEVEL` | `INFO` | Python log level |

## Behaviour

| State | Trigger |
|---|---|
| `Connecting...` | Startup, or broker connection lost (paho reconnects with 1–30 s backoff) |
| `Connected` | Broker connected and subscribed, or a reading arrived after `Stale Data` |
| `Stale Data` | No reading for `DATA_STALE_TIMEOUT_MS`, measured on a monotonic receive clock |
| `Telemetry Error` | Schema or JSON violation. Latched: processing stops and the red banner stays until restart |

## Checks

```bash
bash tools/check_ci.sh   # black, flake8, mypy, secrets, bandit, pytest (80% coverage gate)
```

CI runs the tests on paho-mqtt 1.6.1 (the device image) and 2.x, then builds the container and
runs `.github/actions/smoke-test` against a live `medtech-vitals-publisher`.

## Project structure

```
clinician_ui/          service package (config, contract, state, mqtt_client, server, static/)
tests/                 pytest suite
contracts/             vendored vitals schema and contract pin (do not hand-edit)
deploy/                systemd unit, env file and a reference Yocto recipe
docs/design/           architecture decision records (ADR-001: Qt → web UI)
Dockerfile             runtime image published to GHCR by release.yml
```
