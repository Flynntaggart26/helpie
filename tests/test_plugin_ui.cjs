"use strict";
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync("ui/app.js", "utf8");
const start = source.indexOf("async function renderPlugins()");
const end = source.indexOf("\nasync function togglePluginConfig", start);

test("connected app cards distinguish enabled and blocked plugins", async () => {
  const container = { innerHTML: "", querySelectorAll: () => [] };
  const render = vm.runInNewContext("(" + source.slice(start, end) + ")", {
    $: () => container,
    state: { pluginFilter: "all" },
    escapeHtml: value => String(value).replace(/</g, "&lt;"),
    api: async () => ({ plugins: [
      { name: "github", display_name: "GitHub", version: "1", enabled: true, trusted: true },
      { name: "notion", display_name: "Notion", version: "1", enabled: false, trusted: false, error: "Unavailable" },
    ] }),
  });
  await render();
  assert.match(container.innerHTML, /plugin-card on/);
  assert.match(container.innerHTML, /data-enable="github" checked/);
  assert.match(container.innerHTML, /data-enable="notion"\s+disabled/);
  assert.match(container.innerHTML, /blocked/);
});
