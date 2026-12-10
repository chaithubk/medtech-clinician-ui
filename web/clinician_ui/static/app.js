// Renders /api/events snapshots. No framework, no CDN: the page must work offline on the device.
"use strict";
(function () {
  const $ = (id) => document.getElementById(id);
  const STATUS_CLASS = { "Connected": "ok", "Connecting...": "warn", "Stale Data": "warn" };
  let ageBase = null, ageAt = 0;

  function render(s) {
    const status = $("status");
    status.textContent = s.status;
    status.className = "status " + (STATUS_CLASS[s.status] || "bad");
    const err = $("error");
    err.hidden = !s.global_error;
    err.textContent = s.global_error || "";
    document.body.classList.toggle("stale", s.status !== "Connected");
    const v = s.vitals;
    for (const k of ["hr", "bp", "o2", "temp", "rr", "quality"]) $(k).textContent = v ? v[k] : "--";
    $("sepsis").textContent = v ? v.sepsis_stage : "--";
    $("sirs").textContent = v ? v.sirs : "-";
    $("qsofa").textContent = v ? v.qsofa : "-";
    ageBase = s.age_s; ageAt = performance.now();
    tickAge();
  }

  function tickAge() {
    $("age").textContent = ageBase === null ? "--" : Math.floor(ageBase + (performance.now() - ageAt) / 1000) + "s ago";
  }

  function connect() {
    const es = new EventSource("/api/events");
    es.onmessage = (e) => render(JSON.parse(e.data));
    es.onerror = () => {
      // Fail visible: never leave old numbers looking live if the backend is gone.
      render({ status: "UI backend unreachable", global_error: "", vitals: null, age_s: null });
    };
  }

  setInterval(tickAge, 1000);
  connect();
})();
