"use strict";
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const source = fs.readFileSync("ui/app.js", "utf8");
const start = source.indexOf("function updateOverlayScribble(");
const end = source.indexOf("\nfunction ", start + 1);
const update = vm.runInNewContext("(" + source.slice(start, end) + ")");

test("trail uses monitor-local coordinates and fades independently of selection", () => {
  const line = { setAttribute(k, v) { this[k] = v; }, getAttribute(k) { return this[k]; } };
  const svg = { style: {}, setAttribute(k, v) { this[k] = v; }, getAttribute(k) { return this[k]; }, querySelector() { return line; } };
  const status = {};
  const root = { querySelector(s) { return s.includes("status") ? status : svg; } };
  const monitor = { left: -800, top: 0, width: 800, height: 450 };
  const stroke = { bounds: [-800, 0, 0, 450], status: "selected",
    points: [[-700, 20], [-680, 40]], opacity: .5 };
  update(root, stroke, monitor);
  assert.equal(line.points, "100,20 120,40");
  assert.equal(svg.viewBox, "0 0 800 450");
  assert.equal(svg.style.opacity, "0.5");
  assert.equal(status.hidden, false);
  update(root, { ...stroke, points: [], opacity: 0 }, monitor);
  assert.equal(svg.style.visibility, "hidden");
  assert.match(status.textContent, /Area selected/);
  update(root, stroke, { left: 0, top: 0, width: 800, height: 450 });
  assert.equal(status.hidden, true);
  assert.equal(line.points, "");
});
