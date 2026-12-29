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
  const window = {};
  const context = {document, window, state, $:element, URLSearchParams,
    location:{search:""}, SETTINGS_PAGES:{general:["General"]}, stopTinyDashboard() {}, setSettingsPage() {}, refreshNav() {},
    learningPreview:null};
  const section = (start, end) => {
    const a = source.indexOf(start), b = source.indexOf(end, a);
    assert.ok(a >= 0 && b > a, "missing " + start);
    return source.slice(a, b);
  };
  vm.runInNewContext(section("function setView(", "function formatReviewPath(") +
    section("function installSettingsNavigation(", "async function boot()"), context);
  return {window, state, document, element, context};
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
