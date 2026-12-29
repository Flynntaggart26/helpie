"use strict";
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const source = fs.readFileSync("ui/app.js", "utf8");
const start = source.indexOf("async function send() {");
const end = source.indexOf("\nasync function startListening", start);

function fixture(respond, panel = true) {
  const input = { value: "Synthetic question", style: {} };
  const state = { busy: false };
  const calls = [], notices = [], feedback = [];
  let clock = 100;
  const send = vm.runInNewContext("(" + source.slice(start, end) + ")", {
    $: () => input, state, nextSuggestion: {clear() {}},
    performance: {now: () => ++clock},
    requestAnimationFrame: callback => callback(clock + 1),
    recordUiFeedback: submittedAt => feedback.push(submittedAt),
    streamView: {resume() {}},
    document: { body: { classList: { contains: name => panel && ["desk-panel", "type-panel"].includes(name) } } },
    api: async (path, options) => { calls.push([path, JSON.parse(options.body)]); return respond(path); },
    toast: message => notices.push(message), setStatus: () => {},
  });
  return { input, state, calls, notices, feedback, send };
}

test("failed expansion preserves the draft and does not send", async () => {
  const f = fixture(() => ({ ok: false }));
  await f.send();
  assert.equal(f.input.value, "Synthetic question");
  assert.equal(f.calls.length, 1);
  assert.match(f.notices[0], /expand chat/);
  assert.equal(f.state.busy, false);
});

test("successful expansion sends the companion request", async () => {
  const f = fixture(() => ({ ok: true }));
  await f.send();
  assert.deepEqual(f.calls.map(call => call[0]), ["/api/window", "/api/ask"]);
  assert.equal(f.calls[1][1].source, "companion");
  assert.equal(f.input.value, "");
  assert.deepEqual(f.feedback, [101]);
});

test("failed ask restores the draft", async () => {
  const f = fixture(path => { if (path === "/api/ask") throw Error("offline"); return { ok: true }; });
  await f.send();
  assert.equal(f.input.value, "Synthetic question");
  assert.equal(f.state.busy, false);
});

test("editing while expansion is pending leaves the new draft unsent", async () => {
  let finish;
  const wait = new Promise(resolve => { finish = resolve; });
  const f = fixture(() => wait);
  const sending = f.send();
  f.input.value = "Edited question";
  finish({ ok: true });
  await sending;
  assert.equal(f.input.value, "Edited question");
  assert.equal(f.calls.length, 1);
  assert.match(f.notices[0], /draft changed/);
});

test("closing during expansion prevents the pending send", async () => {
  let finish;
  const wait = new Promise(resolve => { finish = resolve; });
  const f = fixture(() => wait);
  f.state.chatCloseGeneration = 0;
  const sending = f.send();
  f.state.chatCloseGeneration++;
  finish({ ok: true });
  await sending;
  assert.equal(f.input.value, "Synthetic question");
  assert.equal(f.calls.length, 1);
});
