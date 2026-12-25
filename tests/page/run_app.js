// Runs static/app.js against a stub DOM and a manual clock. Reads a list of steps from
// stdin ({"event": snapshot} | {"advance_s": n} | {"error": true}) and prints the page after each.
"use strict";
const fs = require("fs");
const vm = require("vm");

const elements = {};
const element = () => ({
  textContent: "", className: "", hidden: false, children: [], rebuilds: 0,
  append(...nodes) { this.children.push(...nodes); },
  replaceChildren(...nodes) { this.children = nodes; this.rebuilds++; },
});
const bodyClasses = new Set();
let nowMs = 0, onInterval = null, source = null;

vm.runInNewContext(fs.readFileSync(process.argv[2], "utf8"), {
  document: {
    getElementById: (id) => (elements[id] = elements[id] || element()),
    createElement: element,
    body: { classList: { toggle: (c, on) => (on ? bodyClasses.add(c) : bodyClasses.delete(c)) } },
  },
  performance: { now: () => nowMs },
  setInterval: (fn) => { onInterval = fn; },
  EventSource: function () { source = this; },
});

const pages = JSON.parse(fs.readFileSync(0, "utf8")).map((step) => {
  if (step.event) source.onmessage({ data: JSON.stringify(step.event) });
  if (step.error) source.onerror();
  for (let i = 0; i < (step.advance_s || 0); i++) { nowMs += 1000; onInterval(); }
  const page = { stale: bodyClasses.has("stale") };
  for (const [id, el] of Object.entries(elements)) page[id] = el.textContent;
  page.alarm_rebuilds = elements.alarms.rebuilds;
  page.alarms = elements.alarms.children.map((row) => ({
    classes: row.className.split(" "),
    ...Object.fromEntries(row.children.map((cell) => [cell.className, cell.textContent])),
  }));
  return page;
});
process.stdout.write(JSON.stringify(pages));
