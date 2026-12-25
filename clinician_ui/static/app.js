// Renders /api/events snapshots. No framework, no CDN: the page must work offline on the device.
"use strict";
(function () {
  const $ = (id) => document.getElementById(id);
  const STATUS_CLASS = { "Connected": "ok", "Connecting...": "warn", "Stale Data": "warn", "No Data": "warn" };
  const ALARM_STATE = { ACTIVE_ACKED: "Acknowledged", LATCHED_UNACKED: "No longer present, not acknowledged" };
  let last = null, lastAt = 0, shownAlarms = "";

  function receive(s) {
    last = s; lastAt = performance.now();
    render(expire(s, 0));
  }

  // Apply the stale limit here too: a frozen backend keeps the connection open and
  // sends nothing, so the page cannot rely on being told that its data is old.
  function expire(s, elapsed) {
    const old = (age) => age != null && s.stale_after_s != null && age + elapsed > s.stale_after_s;
    const out = Object.assign({}, s);
    if (s.age_s != null) out.age_s = s.age_s + elapsed;
    if (s.status === "Connected" && old(s.age_s)) out.status = "Stale Data";
    if (s.prediction && s.prediction.available && old(s.prediction.age_s)) {
      out.prediction = { available: false, reason: "Prediction stale" };
    }
    if (s.alarms && s.alarms.available && s.alarms.age_s + elapsed > s.alarms.timeout_s) {
      out.alarms = Object.assign({}, s.alarms, { available: false, reason: "No message from the alarm service" });
    }
    return out;
  }

  function render(s) {
    const status = $("status");
    status.textContent = s.status;
    status.className = "status " + (STATUS_CLASS[s.status] || "bad");
    const err = $("error");
    err.hidden = !s.global_error;
    err.textContent = s.global_error || "";
    document.body.classList.toggle("stale", s.status !== "Connected");
    const v = s.vitals;
    $("patient").textContent = v ? v.patient_id || "Unknown" : "--";
    for (const k of ["hr", "bp", "o2", "temp", "rr", "quality"]) $(k).textContent = v ? v[k] : "--";
    $("sepsis").textContent = v ? v.sepsis_stage : "--";
    $("sirs").textContent = v ? v.sirs : "-";
    $("qsofa").textContent = v ? v.qsofa : "-";
    renderPrediction(s.prediction);
    renderAlarms(s.alarms);
    $("age").textContent = s.age_s == null ? "--" : Math.floor(s.age_s) + "s ago";
  }

  // Advisory only (not an alarm): risk is shown only while edge vouches for it.
  function renderPrediction(p) {
    const ok = !!(p && p.available);
    $("risk").textContent = ok ? p.risk + "%" : "--";
    $("risk-level").textContent = ok ? p.level : "";
    $("risk-reason").textContent = ok ? "" : (p && p.reason) || "Unavailable";
    $("prediction").className = "prediction " + (ok ? p.level.toLowerCase() : "unavailable");
  }

  // Never say "no alarms" unless edge said so within the time limit.
  function renderAlarms(a) {
    const ok = !!(a && a.available);
    const items = (a && a.items) || [];
    const status = $("alarm-status");
    if (ok) status.textContent = items.length ? "" : "No alarms";
    else {
      status.textContent = "Alarm monitoring unavailable" + (a && a.reason ? ": " + a.reason : "") +
        (items.length ? ". Last known alarms:" : "");
    }
    status.className = "alarm-status" + (ok ? "" : " unavailable");
    // Rebuild only on a change: replacing the rows restarts their flash.
    const key = JSON.stringify([ok, items]);
    if (key === shownAlarms) return;
    shownAlarms = key;
    $("alarms").replaceChildren(...items.map((item) => alarmRow(item, ok)));
  }

  function alarmRow(a, live) {
    const row = document.createElement("li");
    row.className = "alarm " + a.priority.toLowerCase() + (a.technical ? " technical" : "") +
      (live && a.state !== "ACTIVE_ACKED" ? " unacked" : "") + (live ? "" : " unknown");
    const cell = (name, text) => {
      const span = document.createElement("span");
      span.className = name;
      span.textContent = text;
      row.append(span);
    };
    cell("alarm-priority", (a.technical ? "TECHNICAL " : "") + a.priority);
    cell("alarm-label", a.label);
    cell("alarm-patient", a.patient_id ? "Patient " + a.patient_id : "");
    cell("alarm-time", "Since " + new Date(a.raised_at_ms).toLocaleTimeString("en-GB"));
    cell("alarm-state", ALARM_STATE[a.state] || "");
    return row;
  }

  function tick() {
    if (last) render(expire(last, (performance.now() - lastAt) / 1000));
  }

  function connect() {
    const es = new EventSource("/api/events");
    es.onmessage = (e) => receive(JSON.parse(e.data));
    es.onerror = () => {
      // Fail visible: never leave old numbers looking live if the backend is gone.
      receive({ status: "UI backend unreachable", global_error: "", vitals: null, age_s: null, prediction: null, alarms: null });
    };
  }

  setInterval(tick, 1000);
  connect();
})();
