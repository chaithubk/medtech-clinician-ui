// Runs static/app.js against a stub DOM and a manual clock. Reads a list of steps from
// stdin and prints the page after each:
//   {"event": snapshot} | {"advance_s": n} | {"error": true}
//   {"open": session}       the event stream connects and /api/session answers this
//   {"press": id}           press a button by id, or "ack" for the first Acknowledge button
//   {"submit": [user, pin]} submit the sign-in form
// "reply": [status, body] on a step answers the request that the step makes.
"use strict";
const fs = require("fs");
const vm = require("vm");

const elements = {};
const element = () => ({
  textContent: "", className: "", value: "", hidden: false, children: [], rebuilds: 0,
  focus() {},
  append(...nodes) { this.children.push(...nodes); },
  replaceChildren(...nodes) { this.children = nodes; this.rebuilds++; },
});
const byId = (id) => (elements[id] = elements[id] || element());
const bodyClasses = new Set();
let nowMs = 0, onInterval = null, source = null, reply = null, timers = [], requests = [];

vm.runInNewContext(fs.readFileSync(process.argv[2], "utf8"), {
  document: {
    getElementById: byId,
    createElement: element,
    body: { classList: { toggle: (c, on) => (on ? bodyClasses.add(c) : bodyClasses.delete(c)) } },
  },
  performance: { now: () => nowMs },
  setInterval: (fn) => { onInterval = fn; },
  setTimeout: (fn, ms) => { timers.push({ fn, at: nowMs + ms }); },
  fetch: async (path, options) => {
    requests.push([path, options.body ? JSON.parse(options.body) : null]);
    if (!reply) throw new Error("no answer");
    return { ok: reply[0] < 400, status: reply[0], json: async () => reply[1] };
  },
  EventSource: function () { source = this; },
});

function press(id) {
  if (id !== "ack") return elements[id].onclick();
  const buttons = elements.alarms.children.flatMap((row) => row.children.filter((c) => c.className === "alarm-ack"));
  return buttons[0].onclick();
}

async function play(step) {
  requests = [];
  reply = step.open ? [200, step.open] : step.reply;
  if (step.open) source.onopen();
  if (step.press) press(step.press);
  if (step.submit) {
    byId("sign-in-user").value = step.submit[0];
    byId("sign-in-pin").value = step.submit[1];
    elements["sign-in"].onsubmit({ preventDefault() {} });
  }
  await new Promise(setImmediate);
  if (step.event) source.onmessage({ data: JSON.stringify(step.event) });
  if (step.error) source.onerror();
  for (let i = 0; i < (step.advance_s || 0); i++) {
    nowMs += 1000;
    timers.filter((t) => t.at <= nowMs).forEach((t) => t.fn());
    timers = timers.filter((t) => t.at > nowMs);
    onInterval();
  }
  const page = { stale: bodyClasses.has("stale"), requests, sign_in_open: elements["sign-in"].hidden === false };
  for (const [id, el] of Object.entries(elements)) page[id] = el.textContent;
  page.alarm_rebuilds = elements.alarms.rebuilds;
  page.alarms = elements.alarms.children.map((row) => ({
    classes: row.className.split(" "),
    ...Object.fromEntries(row.children.map((cell) => [cell.className, cell.textContent])),
  }));
  return page;
}

(async () => {
  const pages = [];
  elements["sign-in"].hidden = true; // as in index.html
  for (const step of JSON.parse(fs.readFileSync(0, "utf8"))) pages.push(await play(step));
  process.stdout.write(JSON.stringify(pages));
})();
