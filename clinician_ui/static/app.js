// Renders /api/events snapshots. No framework, no CDN: the page must work offline on the device.
"use strict";
(function () {
  const $ = (id) => document.getElementById(id);
  const STATUS_CLASS = { "Connected": "ok", "Connecting...": "warn", "Stale Data": "warn", "No Data": "warn" };
  const ALARM_STATE = { ACTIVE_ACKED: "Acknowledged", LATCHED_UNACKED: "No longer present, not acknowledged" };
  const ACK_TIMEOUT_MS = 3000;
  const SETTLE_MS = 500;
  let last = null, lastAt = 0, shownAlarms = "";
  let session = { configured: false, user: null }, sessionEnds = 0;
  let shownOrder = "", movedAt = -SETTLE_MS;
  const acks = {}; // alarm_id -> { sentAt } while waiting for edge, or { error } once it failed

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
    expireAcks(items);
    const key = JSON.stringify([ok, items, session.configured, items.map((i) => acks[i.alarm_id] || null)]);
    if (key === shownAlarms) return;
    shownAlarms = key;
    const order = items.map((i) => i.alarm_id).join();
    if (order !== shownOrder) { shownOrder = order; movedAt = performance.now(); }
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
    if (live && session.configured && a.state !== "ACTIVE_ACKED") {
      const ack = acks[a.alarm_id] || {};
      const button = document.createElement("button");
      button.type = "button";
      button.className = "alarm-ack";
      button.textContent = ack.sentAt != null ? "Acknowledging..." : "Acknowledge";
      button.disabled = ack.sentAt != null;
      button.onclick = () => acknowledge(a);
      row.append(button);
      cell("alarm-message", ack.error ? "Not acknowledged: " + ack.error : "");
    }
    return row;
  }

  // Only edge's list can show an alarm as acknowledged. No confirmation in time is a failure.
  function expireAcks(items) {
    for (const id of Object.keys(acks)) {
      const item = items.find((i) => i.alarm_id === id);
      if (!item || item.state === "ACTIVE_ACKED") delete acks[id];
      else if (acks[id].sentAt != null && performance.now() - acks[id].sentAt >= ACK_TIMEOUT_MS) {
        acks[id] = { error: "no confirmation from the alarm service" };
      }
    }
  }

  async function acknowledge(alarm) {
    // The rows just moved: this press, or the second tap of a double tap, was meant for another alarm.
    if (performance.now() - movedAt < SETTLE_MS) return;
    if (!session.user) { showSignIn("Sign in to acknowledge, then press Acknowledge again"); return; }
    const ack = acks[alarm.alarm_id] = { sentAt: performance.now() };
    setTimeout(tick, ACK_TIMEOUT_MS);
    tick();
    const reply = await call("/api/acknowledge", { alarm_id: alarm.alarm_id, patient_id: alarm.patient_id });
    if (reply.ok) setSession(reply.body);
    else if (acks[alarm.alarm_id] === ack) acks[alarm.alarm_id] = { error: reply.body.error };
    if (reply.status === 401) {
      setSession({ configured: true, user: null });
      showSignIn("You were signed out. Sign in, then press Acknowledge again");
    }
    tick();
  }

  async function call(path, body) {
    try {
      const options = { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
      const reply = await fetch(path, body ? options : {});
      return { ok: reply.ok, status: reply.status, body: await reply.json() };
    } catch (_) {
      return { ok: false, status: 0, body: { error: "the dashboard did not answer" } };
    }
  }

  function setSession(s) {
    session = s;
    sessionEnds = performance.now() + (s.expires_in_s || 0) * 1000;
    $("session-user").textContent = s.user ? "Signed in: " + s.user
      : s.configured ? "" : "Sign-in is not set up, so alarms cannot be acknowledged here";
    $("session-button").hidden = !s.configured;
    $("session-button").textContent = s.user ? "Sign out" : "Sign in";
  }

  function showSignIn(message) {
    $("sign-in").hidden = false;
    $("sign-in-error").textContent = message;
    $("sign-in-user").focus();
  }

  function hideSignIn() {
    $("sign-in").hidden = true;
    $("sign-in-user").value = $("sign-in-pin").value = "";
  }

  $("session-button").onclick = async () => {
    if (!session.user) { showSignIn(""); return; }
    const reply = await call("/api/sign-out", {});
    if (reply.ok) setSession(reply.body);
  };
  $("sign-in-cancel").onclick = hideSignIn;
  $("sign-in").onsubmit = async (event) => {
    event.preventDefault();
    const reply = await call("/api/sign-in", { user: $("sign-in-user").value, pin: $("sign-in-pin").value });
    $("sign-in-pin").value = "";
    if (reply.ok) { setSession(reply.body); hideSignIn(); }
    else $("sign-in-error").textContent = reply.body.error;
  };

  function tick() {
    if (session.user && performance.now() >= sessionEnds) setSession({ configured: true, user: null });
    if (last) render(expire(last, (performance.now() - lastAt) / 1000));
  }

  function connect() {
    const es = new EventSource("/api/events");
    es.onopen = loadSession; // also after a reconnect: a restarted server has signed everyone out
    es.onmessage = (e) => receive(JSON.parse(e.data));
    es.onerror = () => {
      // Fail visible: never leave old numbers looking live if the backend is gone.
      receive({ status: "UI backend unreachable", global_error: "", vitals: null, age_s: null, prediction: null, alarms: null });
    };
  }

  async function loadSession() {
    const reply = await call("/api/session");
    if (reply.ok) { setSession(reply.body); tick(); }
  }

  setInterval(tick, 1000);
  connect();
})();
