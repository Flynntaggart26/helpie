const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync("ui/app.js", "utf8");
const css = fs.readFileSync("ui/style.css", "utf8");
const code = source.slice(source.indexOf("let overlayAnnotationRevision ="),
  source.indexOf("function installSettingsNavigation()"));
const timers = new Map();
let nextTimer = 0;
const classes = new Set();
const marker = {
  classList: {add: x => classes.add(x), remove: x => classes.delete(x)},
  _clickTimer: null,
};
let reduced = false;
const root = {
  className: "overlay-root overlay-state-idle",
  classList: {add() {}, remove() {}},
  dataset: {},
  style: {setProperty(name, value) { this[name] = value; }},
  querySelector: selector => selector === ".overlay-marker" ? marker : null,
};
const document = {documentElement: {classList: {contains: () => reduced}},
  querySelector: selector => selector === ".overlay-root" ? root
  : selector === ".overlay-marker" ? marker : null};
const context = vm.createContext({document, window: {matchMedia: () => ({matches: false})}, setTimeout: fn => {
  const id = ++nextTimer;
  timers.set(id, fn);
  return id;
}, clearTimeout: id => timers.delete(id)});
vm.runInContext(code, context);

assert.equal(context.overlayMode("thinking", false), "dots");
assert.equal(context.overlayMode("speaking", false), "orb");
assert.equal(context.overlayMode("speaking", true), "static");
assert.equal(context.overlayMode("thinking", true), "static");
assert.equal(context.overlayMode("idle", false), "cursor");

// Exercise the same state and meter updates used by the overlay poll.
context.setOverlayState("thinking", false, {});
assert.equal(root.dataset.overlayMode, "dots");
context.setOverlayState("speaking", false, {});
assert.equal(root.dataset.overlayMode, "orb");
context.updateSpeechMeter(root, "speaking", 2);
assert.equal(root.dataset.speechMeter, "true");
assert.equal(root.style["--speech-level"], "1");
reduced = true;
context.setOverlayState("speaking", false, {});
assert.equal(root.dataset.overlayMode, "static");
context.updateSpeechMeter(root, "idle", 1);
assert.equal(root.dataset.speechMeter, "false");
assert.equal(root.style["--speech-level"], "0");
reduced = false;

// Repeated hide cleanup must dispose of an outstanding click effect.
for (let i = 0; i < 100; i++) {
  classes.add("is-clicking");
  marker._clickTimer = context.setTimeout(() => {}, 520);
  context.clearOverlayMotion();
  assert.equal(timers.size, 0);
  assert.equal(classes.has("is-clicking"), false);
  assert.equal(marker._clickTimer, null);
}
assert.match(css, /data-overlay-mode="static"/);

// Exercise the native hide/resume hooks without starting a real polling request.
const lifecycleTimers = new Map();
let lifecycleId = 0;
const lifecycleWindow = {matchMedia: () => ({matches: false})};
const lifecycleDocument = {
  documentElement: {classList: {add() {}, toggle() {}, contains: () => false}},
  body: {classList: {add() {}}, appendChild() {}},
  createElement: () => ({}),
  addEventListener() {},
  querySelector: document.querySelector,
};
const lifecycle = vm.createContext({
  document: lifecycleDocument, window: lifecycleWindow, URLSearchParams,
  location: {search: "?screen_primary=1"},
  api: path => path === "/api/overlay/state" ? new Promise(() => {}) : Promise.resolve({}),
  setTimeout: fn => { const id = ++lifecycleId; lifecycleTimers.set(id, fn); return id; },
  clearTimeout: id => lifecycleTimers.delete(id),
});
vm.runInContext(code, lifecycle);
lifecycle.startOverlay();
for (let i = 0; i < 100; i++) {
  classes.add("is-clicking");
  marker._clickTimer = lifecycle.setTimeout(() => {}, 520);
  lifecycleWindow.helpieClearAnnotations();
  lifecycleWindow.helpieOverlayActive = false;
  lifecycleWindow.helpieResumeOverlay();
  assert.equal(lifecycleTimers.size, 0);
  assert.equal(classes.has("is-clicking"), false);
}
process.stdout.write("Interface motion checks passed.\n");
