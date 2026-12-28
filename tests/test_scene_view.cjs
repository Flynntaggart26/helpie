const assert = require("node:assert/strict");
const {viewScale} = require("../ui/scene-view.js");
const renderer = require("../ui/note-3d.js");
assert.equal(viewScale(20), 3);
assert.equal(viewScale(.1), .5);
assert.equal(viewScale(NaN), 1);
function test_scene_view_1() {
  assert.equal(viewScale(Infinity), 1);
  assert.equal(viewScale(1.25), 1.25);
}
const scene = {version:1, schematic:true, camera:{yaw:0,pitch:0,zoom:1},
  primitives:[{id:"body",kind:"box",position:[0,0,0],scale:[1,1,1],rotation:[0,0,0],color:"#547f98"}],
  labels:[{part:"body",text:"Body",position:[1,0,0]}]};
function test_scene_view_2() {
  assert.ok(renderer.validScene(scene));
  let anchor, canvas, label;
  const ctx = new Proxy({
    arc(x,y) { anchor = [x,y]; },
    measureText(s) { return {width:s.length*24}; },
    fillRect(x,y,w,h) { label={x,y,w,h,color:this.fillStyle}; }
  }, {get:(o,k) => o[k] || (() => {})});
  class Element {
    constructor(tag) { this.tag=tag; this.events={}; }
    append() {} appendChild() {} setAttribute() {}
    addEventListener(k,v) { this.events[k]=v; }
    getContext() { return ctx; }
    getBoundingClientRect() { return {width:500,height:320}; }
    setPointerCapture() {}
  }
  global.requestAnimationFrame = fn => { fn(); return 1; };
  try {
    renderer.mount({createElement(tag) {
      const el = new Element(tag);
      if (tag === "canvas") canvas=el;
      return el;
    }},scene);
    // The box spans [-1,1] on each axis. Its right-face anchor is
    // one unit from the center and its bounding radius is sqrt(3).
    const scale = Math.min(500*.43,320*.40)/Math.sqrt(3);
    const closeTo = (x,y) => assert.ok(Math.hypot(anchor[0]-x,anchor[1]-y) <= 2);
    closeTo(250+scale,160);
    canvas.events.pointerdown({button:0,pointerId:1,clientX:0,clientY:0});
    canvas.events.pointermove({pointerId:1,clientX:Math.PI/2/.012,clientY:0});
    // A quarter turn around the vertical axis puts the right face
    // anchor on the viewing axis, at the canvas center.
    closeTo(250,160);
    canvas.events.pointerup({pointerId:1,clientX:Math.PI/2/.012,clientY:0});
    canvas.events.keydown({key:"r",preventDefault() {}});
    closeTo(250+scale,160);
    assert.equal(label.color,"#fffdf5");
    const edge={button:0,pointerId:2,clientX:label.x+label.w-2,clientY:label.y+label.h/2};
    canvas.events.pointerdown(edge);
    canvas.events.pointerup(edge);
    assert.equal(label.color,"#ffe6b9");
  } finally { delete global.requestAnimationFrame; }
  const invalid = structuredClone(scene); invalid.labels[0].part = "missing";
  assert.equal(renderer.validScene(invalid),false);
  invalid.labels[0].part = "body"; invalid.labels[0].position = [5,0,0];
  assert.equal(renderer.validScene(invalid),false);
}
function test_scene_view_3() {
  let next=0, frames=new Map(), disconnects=0, paints=0;
  global.requestAnimationFrame = fn => { frames.set(++next,fn); return next; };
  global.cancelAnimationFrame = id => frames.delete(id);
  global.ResizeObserver = class {observe() {} disconnect() {disconnects++;}};
  const ctx = new Proxy({measureText:s=>({width:s.length*7}),clearRect(){paints++;}},
    {get:(o,k)=>o[k] || (()=>{})});
  class Element {
    constructor(tag){this.tag=tag;this.children=[];this.events={};this.attrs={};}
    append(...v){this.children.push(...v);} appendChild(v){this.children.push(v);}
    setAttribute(k,v){this.attrs[k]=v;} addEventListener(k,v){this.events[k]=v;}
    getContext(){return ctx;} getBoundingClientRect(){return {width:500,height:320};}
    setPointerCapture(){}
  }
  const doc={createElement:t=>new Element(t)};
  const figure=renderer.mount(doc,scene);
  assert.ok(figure.children.some(e=>e.textContent === "Schematic view"));
  const tools=figure.children.find(e=>e.className==="paper-view-tools");
  assert.deepEqual(tools.children.map(e=>e.textContent),["Front","Side","Top","−","+"]);
  for(const button of tools.children) button.onclick();
  assert.equal(frames.size,1);
  figure.setSceneVisible(false);
  assert.equal(frames.size,0);
  figure.setSpeechProgress(null);
  assert.equal(frames.size,0);
  figure.setSceneVisible(true);
  assert.equal(frames.size,1);
  figure.disposeScene();
  assert.equal(frames.size,0);
  assert.equal(disconnects,1);
  figure.setSceneVisible(true);
  assert.equal(frames.size,0);
  delete global.requestAnimationFrame; delete global.cancelAnimationFrame; delete global.ResizeObserver;
}
function test_card_scene_lifecycle() {
  const paperApi = require("../ui/note-card.js");
  const events = [];
  global.HelpieNote3d = {mount() { return {
    setSceneVisible(v) { events.push(["visible",v]); },
    setSpeechProgress() { events.push(["progress"]); },
    disposeScene() { events.push(["disposed"]); }
  }; }};
  const doc = {createElement() { return {appendChild(){}}; }};
  const paper = paperApi.render(doc,{title:"Model",body:"",visual_items:[{kind:"scene3d",scene}]});
  paper.setSpeechProgress({revision:1,scenes:[{visible:false}]});
  paper.setScenesVisible(false);
  paper.disposeScenes();
  assert.deepEqual(events,[["visible",false],["progress"],["visible",false],["disposed"]]);
  delete global.HelpieNote3d;
  const fs = require("node:fs");
  const html = fs.readFileSync(require.resolve("../ui/index.html"),"utf8");
  assert.ok(html.indexOf('src="scene-view.js"') >= 0
    && html.indexOf('src="scene-view.js"') < html.indexOf('src="note-3d.js"'));
}
test_scene_view_1(); test_scene_view_2(); test_scene_view_3(); test_card_scene_lifecycle();
console.log("Scene view tests passed.");
