# ADR-001: Replace the Qt6/QML clinician UI with a Python web dashboard

| Field | Value |
|---|---|
| Status | Accepted, implemented |
| Date | 2026-12-10 |
| Scope | medtech-clinician-ui, medtech-device-os, medtech-platform |
| Supersedes | Qt6/QML UI (clinician-ui ≤ v2.2.0) |
| Amended | 2026-12-25: board names removed; hardware choices are kept in medtech-device-os. The decision is unchanged |
| Implemented in | clinician-ui #14, #15, #16 (v3.0.0, v3.0.1) · device-os #54, #55, #59 · platform #49 |

## Summary

The Qt6 bedside UI was the largest single cost in the Yocto image build, which was approaching
the 290-minute CI step limit. It rendered one static screen, and on the device it ran with
`QT_QPA_PLATFORM=offscreen`, so it never drew to a display. We replaced it with a Python service:
paho-mqtt subscriber, contract validation, stdlib HTTP server and a static page fed by Server-Sent
Events. It adds no compile step and only small pure-Python packages to the image. For a local
bedside panel on the device (Stage 2), the plan is an LVGL front end that reuses the same state
model, not an on-device browser.

**Outcome**

- No Qt recipe is built. A cold image build with no sstate finished in **93 min**
  (device-os #54, run 48594146058).
- The UI keeps parity with Qt and fixes two Qt bugs (see [Functional parity](#functional-parity)).
- Publish-to-paint latency is **4–10 ms** on one host. The service uses **29 MB** of memory and
  starts in **8 ms**.

## Context

### Build cost

Task times reported from the device-os image build (kirkstone, qemuarm64):

| Recipe | Task time |
|---|---:|
| `qtdeclarative` | ~4,327 s |
| `qtdeclarative-native` | ~3,932 s |
| `qtbase` | ~3,424 s |
| `qtbase-native` | ~1,871 s |
| **Qt subtotal** | **~13,554 s** |
| `boost` | ~2,423 s |

`qtbase do_install_ptest_base` alone had cost 5,838 s before ptest was disabled (device-os #52).

### Boost is not a Qt dependency

Nothing in meta-qt6 6.4 or meta-medtech depends on boost. The chain is:

```
tensorflow-lite_2.14.0.bb  DEPENDS  python3-pybind11, python3-pybind11-native
python3-pybind11_2.8.1.bb  DEPENDS  boost          (meta-python, kirkstone, line 6)
```

Removing Qt does not remove boost. That needs a separate `python3-pybind11` change, because
pybind11 is header-only and boost is used only for its tests.

### What the Qt UI actually did

Audit of `src/`, `qml/` and the integration points (clinician-ui ≤ v2.2.0):

| Area | Finding |
|---|---|
| Views | One screen: status line, error banner, HR, BP, SpO2 and Temp cards, quality, last update. `AlarmPanel.qml` and `Dashboard.qml` were empty placeholders |
| Visualisations | No waveforms, no charts, no alarms |
| Display on device | `QT_QPA_PLATFORM=offscreen` in the systemd unit: nothing was drawn on QEMU or on hardware |
| IPC | libmosquitto, subscribing to `medtech/vitals/latest` only. `qtmqtt` was built and shipped but never linked |
| Contract | Hand-written JSON Schema subset validator in C++, fail closed |
| Bugs | `VitalReading::isStale()` hard-coded 5,000 ms and ignored `DATA_STALE_TIMEOUT_MS`. RR, sepsis stage, SIRS and qSOFA were exposed as Q_PROPERTYs but never bound in QML |
| Drift | `MQTT_TOPIC_PREDICTIONS` was set in the device and compose env files but never read. The contract has no predictions schema |

## Decision drivers

1. **Build time.** Stay well inside the 290-min CI step, and leave headroom for Scarthgap.
2. **SBOM footprint.** Every shipped package adds SPDX surface (SPDX 2.2 SBOM is required on `main`).
3. **Alarm-rendering latency.** IEC 60601-1-8 asks for disclosed alarm condition and signal-generation delays.
4. **Functional parity** with the Qt UI, including fail-closed contract handling.
5. **IPC simplicity.** Keep one MQTT stack across the Python services, subscribe-only, and read the broker from env.
6. **Stage 2 display path.** The device may drive a panel or HDMI monitor locally.

## Options considered

| | A. Python backend + web page | B. C + LVGL on DRM/fbdev | C. Go/Rust backend + WPE/Cog kiosk | D. Keep Qt, trim it |
|---|---|---|---|---|
| Shape | Stdlib HTTP + SSE, paho-mqtt, schema validation. A browser views the page | Native C app (libmosquitto, cJSON) drawing straight to the panel | Static binary serves the page. WPE WebKit draws it on the device | Current app with more `PACKAGECONFIG` trims |
| New Yocto recipes | None that compile | lvgl, lv-drivers, cjson (small) | wpewebkit, cog, libwpe, wpebackend-fdo, Wayland, plus a toolchain | None |
| Build time vs Qt | ≈ 0 (install-only, `allarch`) | Minutes (est.) | 1–2 h for wpewebkit alone (est.) | Still ~13.5k s |
| SBOM footprint | Shrinks (Qt, fontconfig, freetype and the GL stack removed) | Shrinks (adds 2–3 small packages) | Likely larger than Qt | Unchanged |
| Alarm render latency | Tens of ms over the network (est.). Measured 4–10 ms on one host | One frame, single process. Lowest and deterministic | Browser frame pipeline on device (est. tens of ms) | Low, but nothing is drawn offscreen |
| IPC binding | Same libraries as vitals-publisher | Port the existing libmosquitto code; rewrite the validator in C | New MQTT client in a new language | Unchanged |
| Repo rules | Compliant | Compliant | **Violates**: `wayland` is in `DISTRO_FEATURES:remove`, and device-os forbids Wayland/X11 | Compliant |

Estimates are marked (est.). Measured figures come from the runs cited in this document.

## Decision

**Adopt A now, and plan B for the Stage 2 local display. Reject C and D.**

- A removes the whole Qt cost, adds no compiled code, and fits Stage 1, where the UI is viewed
  from a host browser (QEMU forwards host `:8080` to guest `:8080`).
- `clinician_ui/state.py` (`DashboardState`) has no transport or rendering code. If a panel or
  HDMI monitor is attached to the device, an LVGL front end consumes the same snapshots.
  LVGL on DRM dumb buffers needs neither OpenGL nor Wayland.
- C was rejected because an on-device browser would cost roughly what Qt costs and breaks the
  no-Wayland rule. D was rejected because trimming cannot remove `qtbase`/`qtdeclarative` and
  their `-native` builds.

## Architecture

```
vitals-publisher ──MQTT──► mosquitto ──► clinician_ui.mqtt_client (subscribe only)
                                              │
                                              ▼
                               clinician_ui.contract (fastjsonschema, fail closed)
                                              │
                                              ▼
                               clinician_ui.state.DashboardState  (lock-protected, display-agnostic)
                                   │                               │
                                   ▼                               ▼
                 clinician_ui.server (/api/state, /api/events SSE)   Stage 2: LVGL front end on DRM
                                   │
                                   ▼
                     browser (host, nurse station, kiosk)
```

| Concern | Implementation |
|---|---|
| Config | `MQTT_BROKER`, `MQTT_PORT`, `MQTT_TOPIC_VITALS`, `DATA_STALE_TIMEOUT_MS`, `MEDTECH_VITALS_SCHEMA`, `UI_HTTP_BIND` (default `127.0.0.1`), `UI_HTTP_PORT` |
| Single writer | The UI publishes only acknowledgement requests (`medtech/alarms/ack`, since the alarm work). Tests assert that connecting publishes nothing |
| Fail closed | A payload that violates the contract is never displayed. An unusable schema at startup latches `Telemetry Error`. (Amended: a single bad payload used to latch until restart, which hid every later valid reading) |
| Staleness | Measured on a monotonic receive clock against `DATA_STALE_TIMEOUT_MS`, so it is immune to publisher clock skew |
| Fail visible | If the SSE stream drops, the page blanks its values instead of leaving stale numbers on screen |
| Hardening | systemd `DynamicUser`, `ProtectSystem=strict`, `NoNewPrivileges`. Static files are served only from a fixed directory |
| Device runtime | `python3`, `python3-paho-mqtt` (1.6.1), `python3-fastjsonschema`. The recipe is `allarch` with configure and compile set to `noexec` |

### Functional parity

| Qt behaviour | Web implementation |
|---|---|
| Status: Connecting / Connected / Stale Data / Telemetry Error | Same strings, `state.py` |
| HR, BP, SpO2, Temp, quality, last update | Same, plus RR, sepsis stage, SIRS and qSOFA (Qt had these unrendered) |
| Fail-closed red banner | Same, latched |
| Reconnect with backoff | paho `reconnect_delay_set(1, 30)` |
| Platform E2E log markers | Unchanged: `Payload received on '<topic>'`, `UIModel: vitals applied to data model`, `UI model updated` |
| Stale timeout | **Fixed**: honours `DATA_STALE_TIMEOUT_MS` |

## Evidence

| Check | Result | Source |
|---|---|---|
| Qt-free image, cold build (no sstate) | 93 min, 0 Qt recipes, 3,059 tasks | device-os #54, run 48594146058 |
| Main image build with SBOM (warm cache) | Green in 15 min; `medtech-clinician-ui-3.0.0` in rootfs; SPDX `.spdx.tar.zst` produced | device-os run 48644026235 |
| Platform E2E with the v3.0.0 image | All integration tests passed, including `/api/state` Connected with vitals | platform #49 CI |
| Release image smoke test | Passed against live `medtech-vitals-publisher` | clinician-ui v3.0.0 release run 48608309048 |
| Unit tests | 39 passed, 96 % coverage, on paho 1.6.1 and 2.x | clinician-ui CI |
| Publish → DOM paint | 4–10 ms steady state (first event 292 ms: cached snapshot) | Local run, mosquitto 2, headless Chromium |
| Footprint | 29 MB RSS, 8 ms startup after interpreter launch | Local run |

## Consequences

**Positive**

- About 13.5k s of task time removed, and meta-qt6, `opengl` and `qt6-layer` are gone from the
  layer set and CI.
- Smaller SBOM and attack surface. The UI uses the same Python stack as vitals-publisher.
- One state model serves every front end. The Stage 2 panel is additive.

**Negative / risks**

| Risk | Mitigation |
|---|---|
| Stage 1 has no on-device display | Accepted. Qt drew nothing either (offscreen). Stage 2 adds LVGL |
| The dashboard listens on the network (`:8080`) | Bound to loopback by default. Deployments opt in with `UI_HTTP_BIND=0.0.0.0`. Read-only endpoints. A unit sandbox |
| Browser-side latency depends on the viewer | Measure end to end on the target network before any alarm claim (see follow-ups) |
| `jsonschema` ≥ 4.18 pulls `rpds-py`, and so the Rust toolchain, on Scarthgap | Replaced with `fastjsonschema` in clinician-ui #16 and device-os #59, with parity tests against `jsonschema` |
| Dropping `opengl` invalidates many sstate signatures | One-off cold build. Main has since been rebuilt warm |

## Follow-ups

| Item | Owner repo |
|---|---|
| Remove boost: `python3-pybind11` bbappend (`DEPENDS:remove = "boost"`), saving ~1,200 s + ~660 s (native) + ~275 s install | medtech-device-os |
| Boot-test the image in QEMU and open `http://localhost:8080` (CI builds but does not boot) | medtech-device-os |
| Stage 2 LVGL front end on DRM for a local panel, driven by `DashboardState` | medtech-clinician-ui |
| Predictions view: add a predictions schema to the contract, then subscribe to `medtech/predictions/sepsis` | medtech-telemetry-contract → clinician-ui |
| Alarm rendering with measured, disclosed delays (IEC 60601-1-8) | medtech-clinician-ui |
