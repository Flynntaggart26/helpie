const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const {markPosition} = require("../ui/focus-marks.js");
assert.deepEqual(markPosition([.5,.5],[800,600],true), [400,300]);
assert.equal(markPosition([.5,.5],[800,600],false), null);
for (const xy of [[NaN,.5],[-1,0],[1,2],[true,0],null]) {
  assert.equal(markPosition(xy,[800,600],true), null);
}
assert.equal(markPosition([.5,.5],[0,600],true), null);

function test_focus_marks_1() {
  class Element {
    constructor(tag) { this.tag = tag; this.childNodes = []; this.namespaceURI = "svg"; this.textContent = ""; }
    setAttribute(k,v) { this[k] = v; }
    appendChild(child) {
      if (child.parent) child.parent.childNodes = child.parent.childNodes.filter(n => n !== child);
      child.parent = this; this.childNodes.push(child); return child;
    }
    get lastElementChild() { return this.childNodes.at(-1); }
    querySelector() { return this.childNodes[0] || null; }
    querySelectorAll() { return []; }
    remove() { if (this.parent) this.parent.childNodes = this.parent.childNodes.filter(n => n !== this); }
  }
  const root = new Element("root"), caption = new Element("caption"), desc = new Element("description");
  root.querySelector = () => desc;
  const document = {
    createElementNS: (_,tag) => new Element(tag),
    querySelector: s => s === ".overlay-root" ? root : s === ".overlay-caption" ? caption
      : s === ".overlay-description" ? desc : s === ".overlay-annotations" ? root.childNodes.find(n => n.tag === "svg") : null
  };
  const source = fs.readFileSync("ui/app.js","utf8");
  const code = source.slice(source.indexOf("const VISUAL_ANNOTATION_SCHEMA_VERSION"), source.indexOf("function startOverlay()"));
  const context = vm.createContext({document, HelpieMarkPosition: markPosition, setTimeout: () => 1, clearTimeout: () => {}});
  vm.runInContext(code,context);
  const monitor = {primary:true,left:-800,top:0,width:800,height:600};
  const base = {schema_version:1,frame:{bounds:[-800,0,0,600],width:800,height:600}};
  const mark = {kind:"underline",x1:.2,y1:.4,x2:.7,y2:.4};
  context.updateOverlayAnnotations({...base,revision:2,turn_id:2,items:[mark]}, monitor);
  assert.ok(document.querySelector(".overlay-annotations"));
  context.updateOverlayAnnotations({...base,revision:3,turn_id:3,items:[],selection_prompt:"I found multiple questions. Choose one by number."}, monitor);
  assert.equal(caption.textContent,"I found multiple questions. Choose one by number.");
  assert.ok(!document.querySelector(".overlay-annotations"));
  context.updateOverlayAnnotations({...base,revision:2,turn_id:2,items:[mark]}, monitor);
  assert.equal(root.childNodes.length,0);
  context.updateOverlayAnnotations({...base,revision:4,turn_id:4,items:[mark]}, monitor);
  assert.ok(document.querySelector(".overlay-annotations"));
  context.updateOverlayAnnotations({...base,revision:4,turn_id:4,items:[mark]}, {...monitor,width:700});
  assert.equal(root.childNodes.length,0);
  context.updateOverlayAnnotations({...base,revision:4,turn_id:4,items:[mark]}, {...monitor,width:700});
  assert.equal(root.childNodes.length,0);
  context.updateOverlayAnnotations({...base,revision:5,turn_id:5,items:[mark]}, monitor);
  context.clearOverlayAnnotations();
  assert.equal(root.childNodes.length,0);
}
test_focus_marks_1();
process.stdout.write("Focus mark checks passed.\n");
