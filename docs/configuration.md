# Configuration and behaviour

Moved from the root README.

## Configuration

| Variable | Default | Description |
|---|---|---|
| `MQTT_BROKER` | `localhost` | MQTT broker hostname |
| `MQTT_PORT` | `1883` | MQTT broker port |
| `MQTT_TOPIC_VITALS` | `medtech/vitals/latest` | Topic to subscribe to (subscribe only) |
| `MQTT_TOPIC_PREDICTIONS` | `medtech/predictions/sepsis` | Sepsis prediction topic |
| `MQTT_TOPIC_STATUS` | `medtech/predictions/status` | Retained edge model status topic |
| `MEDTECH_PREDICTIONS_SCHEMA_DIR` | first of `/usr/share/medtech/contracts/predictions`, `/usr/share/medtech/contracts/schemas/predictions`, `contracts/schemas/predictions` | Directory holding the two prediction schemas |
| `MQTT_TOPIC_ALARM_STATE` | `medtech/alarms/state` | Alarm list written by edge-analytics |
| `MQTT_TOPIC_ALARM_ACK` | `medtech/alarms/ack` | Acknowledgement requests, the only topic the dashboard writes |
| `UI_USERS_FILE` | none | Users who may acknowledge alarms, see [Acknowledging](#acknowledging). Without it nobody can sign in |
| `MEDTECH_ALARMS_SCHEMA_DIR` | first of `/usr/share/medtech/contracts/alarms`, `/usr/share/medtech/contracts/schemas/alarms`, `contracts/schemas/alarms` | Directory holding the alarm state and acknowledgement schemas |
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
| `Stale Data` | No reading for `DATA_STALE_TIMEOUT_MS`, measured on a monotonic receive clock. The page applies the same limit itself, so a frozen server also turns stale |
| `No Data` | Connected, but no valid reading for `DATA_STALE_TIMEOUT_MS` since connecting |
| `Telemetry Error` | The contract schema or pin cannot be loaded at startup. Latched until restart |

A payload that is not valid JSON or violates the schema is dropped. The last valid reading stays on screen, a red banner gives the reason until the next valid reading, and the stale timer keeps running. A bad prediction hides the sepsis risk the same way.

## Watchdog

Under systemd (`Type=notify`, `WatchdogSec=30s` or more) the dashboard reports every 5 s that it works: its HTTP server answers a request and its MQTT thread runs. When either stops, it goes silent and systemd restarts it, which signs users out. A lost broker or a silent edge causes no restart, because the screen reports those itself. Outside systemd nothing is sent.


## Alarms

Educational demo on synthetic data, not for clinical use. The colours, flash rates and layout are this project's own choices, and no conformity with an alarm standard is claimed.

Edge-analytics decides when an alarm starts and ends. The dashboard shows its list and lets a signed-in user ask to acknowledge an alarm.

| Alarm | Colour | While not acknowledged | Words shown |
|---|---|---|---|
| High | Red | Flashes twice a second | `HIGH` |
| Medium | Yellow | Flashes once every 2 s | `MEDIUM` |
| Low | Yellow | Steady | `LOW` |
| Technical | Grey border plus its priority colour | As its priority | `TECHNICAL` and the priority |

- The most urgent alarm is on top. Within a priority, alarms that are not acknowledged come first.
- "No alarms" appears only while edge confirms it. After 15 s without a message the screen says "Alarm monitoring unavailable" and shows the last known alarms without flashing.
- A retained message shows its alarms but does not count as confirmation, because edge may have stopped hours ago.
- A condition the dashboard does not know is shown by its code.

### Acknowledging

Add a user, or change a PIN, with `python3 -m clinician_ui.auth nurse-01 /path/to/users.json`. It asks for a PIN of 6 to 12 digits and stores only a salted hash. Use a code, never a name, because the code is sent with each acknowledgement. The file is readable only by its owner, so run the command as the account that runs the dashboard. New users need no restart.

- An acknowledgement is a request to edge. The alarm shows "Acknowledged" only when edge's list says so.
- Without a confirmation within 3 s the row says "Not acknowledged" and keeps flashing.
- Nothing is sent while the broker is disconnected or edge is silent, so a request cannot arrive late.
- A press within 0.5 s of the rows moving is ignored, so a double tap cannot acknowledge the next alarm.
- A user is signed out 5 minutes after signing in or after the last acknowledgement, and when the dashboard restarts. Five wrong PINs lock that user code for a minute.

Limit: the page uses plain HTTP, so anyone who can watch the network can read a PIN, and any browser that reaches the dashboard can sign in. Use it only on a trusted network.
