// Renders /api/events snapshots. No framework, no CDN: the page must work offline on the device.
"use strict";
(function () {
  const $ = (id) => document.getElementById(id);
  const STATUS_CLASS = { "Connected": "ok", "Connecting...": "warn", "Stale Data": "warn", "No Data": "warn" };
  let last = null, lastAt = 0;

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

  function tick() {
    if (last) render(expire(last, (performance.now() - lastAt) / 1000));
  }

  function connect() {
    const es = new EventSource("/api/events");
    es.onmessage = (e) => receive(JSON.parse(e.data));
    es.onerror = () => {
      // Fail visible: never leave old numbers looking live if the backend is gone.
      receive({ status: "UI backend unreachable", global_error: "", vitals: null, age_s: null, prediction: null });
    };
  }

  setInterval(tick, 1000);
  connect();
})();
