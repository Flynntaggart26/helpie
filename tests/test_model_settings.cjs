"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync("ui/app.js", "utf8");
const start = source.indexOf("let ollamaStatusTimer");
const end = source.indexOf("async function refreshOllamaStatus()", start);
assert.ok(start >= 0 && end > start);

function harness() {
  const elements = new Map();
  function element(id) {
    if (!elements.has(id)) elements.set(id, {
      value: "", checked: false, disabled: false, textContent: "", children: [], listeners: {},
      replaceChildren() { this.children = []; this.value = ""; },
      append(child) { this.children.push(child); },
      addEventListener(type, fn) { this.listeners[type] = fn; },
      fire(type) { return this.listeners[type](); },
    });
    return elements.get(id);
  }
  const pending = [];
  const calls = [];
  const clock = {
    jobs: [],
    schedule(fn) { this.jobs.push(fn); },
    tick() { this.jobs.splice(0).forEach(fn => fn()); },
  };
  const context = {
    $: element, state: { settings: { ollama_url: "http://localhost:11434" } },
    document: { createElement() { return {}; } },
    api(path, options) {
      calls.push([path, options]);
      return new Promise((resolve, reject) => pending.push({ resolve, reject }));
    },
  };
  vm.runInNewContext(source.slice(start, end), context);
  context.bindOllamaModelSettings();
  element("set-ollama-url").value = "http://localhost:11434";
  element("set-ollama-model").value = "text";
  return { element, pending, calls, clock };
}

async function main() {
  const h = harness();
  const el = h.element;
  el("ollama-vision-only").checked = true;
  const finding = el("ollama-models-refresh").fire("click");
  assert.equal(h.calls[0][0], "/api/ollama/models");
  assert.equal(JSON.parse(h.calls[0][1].body).vision, true);
  h.pending.shift().resolve({ models: [
    { name: "text", capabilities: ["completion"] },
    { name: "qwen3-vl:8b", capabilities: ["vision"] },
  ] });
  await finding;
  assert.equal(el("ollama-models-list").value, "qwen3-vl:8b");
  assert.equal(el("set-ollama-model").value, "text");
  el("ollama-model-apply").fire("click");
  assert.equal(el("set-ollama-model").value, "qwen3-vl:8b");
  assert.equal(h.calls.length, 1);

  const timeout = el("ollama-models-refresh").fire("click");
  h.clock.schedule(() => h.pending.shift().reject(new Error("timeout")));
  h.clock.tick();
  await timeout;
  assert.equal(el("set-ollama-url").value, "http://localhost:11434");
  assert.equal(el("set-ollama-model").value, "qwen3-vl:8b");
  assert.match(el("ollama-models-status").textContent, /Could not read/);

  const stale = el("ollama-models-refresh").fire("click");
  el("set-ollama-url").value = "http://localhost:12345";
  el("set-ollama-url").fire("input");
  h.pending.shift().resolve({ models: [{ name: "stale", capabilities: ["vision"] }] });
  await stale;
  assert.equal(el("ollama-models-list").disabled, true);
  await el("ollama-models-refresh").fire("click");
  assert.equal(h.calls.length, 3);
  assert.match(el("ollama-models-status").textContent, /Save the local address/);

  const empty = harness();
  const done = empty.element("ollama-models-refresh").fire("click");
  empty.pending.shift().resolve({ models: [] });
  await done;
  assert.equal(empty.element("ollama-model-apply").disabled, true);
  assert.match(empty.element("ollama-models-status").textContent, /No compatible/);
  process.stdout.write("Model settings checks passed.\n");
}
main().catch(error => { console.error(error); process.exitCode = 1; });
