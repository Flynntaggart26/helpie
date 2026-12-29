"use strict";
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync("ui/app.js", "utf8");

function settingsHarness() {
  const active = new Set();
  const fields = new Map();
  const element = id => {
    if (!fields.has(id)) fields.set(id, {id, value:"", focus() { this.focused = true; },
      classList: {toggle(name, on) { if (on) active.add(id + ":" + name); else active.delete(id + ":" + name); },
        contains(name) { return active.has(id + ":" + name); }}});
    return fields.get(id);
  };
  const document = {getElementById:element, body:element("body"), querySelectorAll(selector) {
    return selector === ".view" ? [element("view-settings"), element("view-chat")] : [];
  }};
  const state = {view:"chat", settingsPage:"general"};
  let microphoneLoads = 0;
  const window = {};
  const context = {document, window, state, $:element, URLSearchParams,
    location:{search:""}, SETTINGS_PAGES:{general:["General"]}, stopTinyDashboard() {}, setSettingsPage() {}, refreshNav() {},
    learningPreview:null, loadMicrophones() { microphoneLoads++; }};
  const section = (start, end) => {
    const a = source.indexOf(start), b = source.indexOf(end, a);
    assert.ok(a >= 0 && b > a, "missing " + start);
    return source.slice(a, b);
  };
  vm.runInNewContext(section("function setView(", "function formatReviewPath(") +
    section("function installSettingsNavigation(", "async function boot()"), context);
  return {window, state, document, element, context, microphoneLoads: () => microphoneLoads};
}

test("cold startup applies a pending settings request after initialization", () => {
  const h = settingsHarness();
  h.window.helpieSettingsPending = true;
  h.context.installSettingsNavigation();
  h.context.finishInitialNavigation();
  assert.ok(h.document.getElementById("view-settings").classList.contains("active"));
  assert.equal(h.window.helpieSettingsPending, false);
});

test("repeated settings requests reuse the view and preserve unsaved fields", () => {
  const h = settingsHarness();
  h.context.installSettingsNavigation();
  h.window.helpieOpenSettings();
  h.element("set-name").value = "unsaved";
  h.window.helpieOpenSettings();
  assert.ok(h.document.getElementById("view-settings").classList.contains("active"));
  assert.equal(h.element("set-name").value, "unsaved");
  assert.equal(h.state.view, "settings");
  assert.equal(h.microphoneLoads(), 1);
});

test("shell settings navigation reuses the main page and redirects a cold splash", () => {
  const rust = fs.readFileSync("src-tauri/src/main.rs", "utf8");
  const match = rust.match(/window\.eval\(&format!\(r#"([^"]*helpieSettingsPending[^"]*)"#/);
  assert.ok(match);
  const script = match[1].replaceAll("{{", "{").replaceAll("}}", "}")
    .replaceAll("{base}", "http://127.0.0.1:8765");
  let navigations = [];
  const location = {origin:"http://127.0.0.1:8765", replace(url) { navigations.push(url); }};
  let opens = 0;
  const window = {helpieOpenSettings() { opens++; }};
  const context = {window, location};
  vm.runInNewContext(script, context);
  vm.runInNewContext(script, context);
  assert.equal(opens, 2);
  assert.deepEqual(navigations, []);
  delete window.helpieOpenSettings;
  vm.runInNewContext(script, context);
  assert.equal(window.helpieSettingsPending, true);
  location.origin = "tauri://localhost";
  vm.runInNewContext(script, context);
  assert.deepEqual(navigations, ["http://127.0.0.1:8765/?view=settings"]);
});

test("a settings request during initialization wins over the initial URL", () => {
  const h = settingsHarness();
  h.context.location.search = "?view=chat";
  h.context.installSettingsNavigation();
  h.window.helpieOpenSettings();
  h.context.finishInitialNavigation();
  assert.equal(h.state.view, "settings");
  assert.equal(h.window.helpieSettingsPending, false);
});

test("Ctrl+K opens settings and focuses search", () => {
  const h = settingsHarness();
  h.context.installSettingsNavigation();
  const keyHandler = source.match(/if \(event\.ctrlKey && event\.key\.toLowerCase\(\) === "k"\) \{([\s\S]*?)\n    \}/);
  assert.ok(keyHandler);
  let prevented = false;
  vm.runInNewContext(keyHandler[1].replace("return;", ""), {...h.context,
    event:{preventDefault() { prevented = true; }}});
  assert.ok(prevented);
  assert.equal(h.state.view, "settings");
  assert.ok(h.element("settings-search").focused);
});

test("microphone enumeration preserves a selection made while loading and ignores stale results", async () => {
  const h = settingsHarness();
  const pending = [];
  const rendered = [];
  Object.assign(h.context, {
    state: h.state,
    api: () => new Promise(resolve => pending.push(resolve)),
    fillSelect: (element, devices, selected) => {
      element.value = String(selected);
      rendered.push(devices.map(device => String(device.index)));
    },
  });
  h.state.view = "settings";
  h.state.mics = [];
  const start = source.indexOf("function renderMicrophones(");
  const end = source.indexOf("function applyTheme(", start);
  assert.ok(start >= 0 && end > start);
  vm.runInNewContext("let microphoneRequest = 0;\n" + source.slice(start, end), h.context);
  const first = h.context.loadMicrophones();
  const second = h.context.loadMicrophones();
  h.element("set-mic").value = "7";
  pending[1]({mics: [{index: 7, name: "Synthetic microphone"}]});
  await second;
  pending[0]({mics: [{index: 2, name: "Stale microphone"}]});
  await first;
  assert.equal(h.element("set-mic").value, "7");
  assert.equal(h.state.mics[0].index, 7);
  assert.equal(rendered.length, 1);
});
