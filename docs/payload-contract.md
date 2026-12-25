# MQTT payload contract

Moved from the root README.

## MQTT Payload Contract

The app subscribes to `medtech/vitals/latest` (`MQTT_TOPIC_VITALS`), plus `medtech/predictions/sepsis` and `medtech/predictions/status` for the advisory sepsis risk line. Risk is shown only while it is fresh, contract-valid and the edge model is not degraded; a prediction failure never affects the vitals display. It also subscribes to `medtech/alarms/state` for the alarm list, and publishes requests to `medtech/alarms/ack` when a signed-in user acknowledges an alarm, see [configuration.md](configuration.md#alarms).

**Contract source of truth:** [chaithubk/medtech-telemetry-contract](https://github.com/chaithubk/medtech-telemetry-contract)  
**Structured pin metadata:** [`contracts/contract-pin.json`](../contracts/contract-pin.json)  
**Copied schema (canonical path):** [`contracts/schemas/vitals/vitals.schema.json`](../contracts/schemas/vitals/vitals.schema.json)

The pin metadata includes canonical orchestration keys used by the platform:
- `contract_repo`
- `tag`
- `commit_sha`
- `schema_path`
- `local_schema`
- `compatibility.classification`

Update workflow: modify the copied schema and `contracts/contract-pin.json` together,
then run `tools/check_ci.sh`. See `contracts/README.md` for the full procedure.

Runtime schema path resolution:
- `MEDTECH_VITALS_SCHEMA` (if set)
- else `consumer.runtime_schema_path` from `MEDTECH_CONTRACT_PIN` (default `/usr/share/medtech/contracts/contract-pin.json`)
- fallback: `/usr/share/medtech/contracts/schemas/vitals/vitals.schema.json`

**Version rule (ADR 0003):** `clinician_ui/contract_compat.py` (copied unchanged from the contract repo's `helpers/python/`, vectors in `tests/vectors/`) checks `version` against the pin before schema validation. Other MAJOR or a non-`M.N.P` version: the payload is dropped, logged and counted, the last valid state is kept and the stream does not fail closed. Newer MINOR: warning, unknown top-level fields stripped, then validated. At or below the pin an unknown field is still a contract violation. Each release declares its contract in the `org.medtech.contract.version` image label and a `Contract:` release-notes line; a contract MAJOR change is a service MAJOR bump.

The dashboard loads the runtime schema at startup and then validates every
incoming payload against it. If schema loading fails, the vitals stream fails
closed and a persistent telemetry error banner is shown. A payload that violates
the contract is dropped: the banner shows the reason until the next valid payload,
and the last valid reading turns stale if none arrives.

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

