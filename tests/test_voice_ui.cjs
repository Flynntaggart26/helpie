"use strict";
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const source = fs.readFileSync("ui/app.js", "utf8");
const start = source.indexOf("function updateSpeechMeter(");
const end = source.indexOf("\nasync function ", start);
const update = vm.runInNewContext("(" + source.slice(start, end) + ")");

test("speech meter follows speaking state and clears on stop", () => {
  const properties = {};
  const root = { dataset: {}, style: { setProperty(k, v) { properties[k] = v; } } };
  update(root, "speaking", 0.7);
  assert.equal(root.dataset.speechMeter, "true");
  assert.equal(properties["--speech-level"], "0.7");
  update(root, "idle", 0.7);
  assert.equal(root.dataset.speechMeter, "false");
  assert.equal(properties["--speech-level"], "0");
  for (const invalid of [null, undefined, NaN, Infinity]) {
    update(root, "speaking", invalid);
    assert.equal(root.dataset.speechMeter, "false");
  }
  update(root, "speaking", 2);
  assert.equal(properties["--speech-level"], "1");
  update(root, "speaking", -1);
  assert.equal(properties["--speech-level"], "0");
  update(null, "idle", null);
});
