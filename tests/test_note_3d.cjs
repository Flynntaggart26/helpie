const assert = require("node:assert/strict");
const renderer = require("../ui/note-3d.js");
const scene = {
  version:1, camera:{yaw:0, pitch:0, zoom:1},
  primitives:[{kind:"ellipsoid", position:[0,0,0], scale:[2,1,1], rotation:[0,0,0], color:"#547f98"},
    {kind:"fin", position:[0,1,0], scale:[.6,.8,.1], rotation:[0,0,0], color:"#355c77"}],
  labels:[{text:"Fin", position:[0,1.7,0]}]
};
assert.ok(renderer.validScene(scene));
assert.equal(renderer.prepare(scene).faces.length, 245);
for (const change of [
  s => s.primitives[0].kind = "url",
  s => s.primitives[0].position[0] = Infinity,
  s => s.labels[0].text = "https://example.invalid",
  s => s.labels[0].text = "x".repeat(257),
  s => s.primitives = Array(65).fill(s.primitives[0]),
  s => s.labels = Array(129).fill(s.labels[0]),
  s => s.camera.zoom = 3,
  s => s.extra = "script"
]) {
  const invalid = structuredClone(scene); change(invalid);
  assert.equal(renderer.prepare(invalid), null);
}
let first, paints = 0, canvas;
const ctx = {
  clearRect() { paints++; first = null; }, setTransform() {}, beginPath() {},
  moveTo(x,y) { if (!first) first = [x,y]; }, lineTo() {}, closePath() {},
  fill() {}, stroke() {}, arc() {}, fillRect() {}, strokeRect() {}, fillText() {},
  measureText(s) { return {width:s.length*7}; }
};
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.events = {}; this.attrs = {}; }
  append(...items) { this.children.push(...items); }
  appendChild(item) { this.children.push(item); }
  setAttribute(k,v) { this.attrs[k] = v; }
  addEventListener(k,fn) { this.events[k] = fn; }
  getBoundingClientRect() { return {width:500,height:320}; }
  getContext() { return ctx; }
  setPointerCapture() {}
}
const doc = {createElement(tag) { const e = new Element(tag); if (tag === "canvas") canvas = e; return e; },
  createElementNS(ns,tag) { return new Element(tag); }};
global.requestAnimationFrame = fn => fn();
const figure = renderer.mount(doc, scene);
const initial = first.slice();
canvas.events.pointerdown({button:0,pointerId:1,clientX:10,clientY:10});
canvas.events.pointermove({pointerId:1,clientX:50,clientY:24});
assert.notDeepEqual(first, initial);
canvas.events.pointerup({pointerId:1});
let prevented = false;
for (let i=0; i<30; i++) canvas.events.wheel({deltaY:-100,preventDefault() { prevented = true; }});
const maximumZoom = first.slice();
canvas.events.wheel({deltaY:-100,preventDefault() {}});
assert.deepEqual(first, maximumZoom);
for (let i=0; i<40; i++) canvas.events.wheel({deltaY:100,preventDefault() {}});
const minimumZoom = first.slice();
canvas.events.wheel({deltaY:100,preventDefault() {}});
assert.deepEqual(first, minimumZoom);
assert.ok(prevented);
canvas.events.keydown({key:"r",preventDefault() {}});
assert.deepEqual(first, initial);
assert.ok(paints > 2);
figure.children[1].children[0].onclick();
assert.deepEqual(first, initial);
const fallback = renderer.mount({...doc, createElement(tag) {
  const e = new Element(tag); e.getContext = () => null; return e;
}}, scene);
assert.equal(fallback.children[0].tag, "svg");
assert.equal(fallback.children[0].children.length, 245);
assert.notEqual(renderer.mount(doc, scene), figure);
// Notebook preview and image-based PNG/PDF use drawFrame. SVG uses the same projection.
const frames = renderer.frames([{kind:"scene3d",scene}], 500, 320);
assert.equal(frames.length, 1);
assert.equal(frames[0].index, 0);
let fills = 0;
const preview = {...ctx, save() {}, restore() {}, translate() {}, rect() {}, clip() {},
  fill() { fills++; }};
renderer.drawFrame(preview, frames[0]);
assert.ok(fills >= 245);
const svgTools = require("../ui/note-svg.js");
const svg = svgTools.build([{kind:"scene3d",scene}], [], 500, 320);
assert.ok(svg.includes("<polygon") && svg.includes(">Fin</text>"));
assert.ok(svgTools.describe([{kind:"scene3d",scene}], []).includes("scene3d: Fin"));
const escaped = structuredClone(scene);
escaped.labels[0].text = "<script>";
const safeSvg = svgTools.build([{kind:"scene3d",scene:escaped}], [], 500, 320);
assert.ok(safeSvg.includes("&lt;script&gt;") && !safeSvg.includes("<script>"));
assert.equal(renderer.frames([{kind:"scene3d",scene:{}}], 500, 320).length, 0);
delete global.requestAnimationFrame;
console.log("Interactive 3D card tests passed.");
