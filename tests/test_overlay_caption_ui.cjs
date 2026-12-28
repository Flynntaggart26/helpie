const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync("ui/app.js", "utf8");
const code = source.slice(source.indexOf("let overlayAnnotationTimer = null;"),
  source.indexOf("function startOverlay()"));
class Element {
  constructor(tag) {
    this.tag = tag;
    this.childNodes = [];
    this.namespaceURI = "svg";
    this.textContent = "";
    this.hidden = false;
  }
  setAttribute(key, value) { this[key] = value; }
  appendChild(child) {
    if (child.parent) child.parent.childNodes = child.parent.childNodes.filter(node => node !== child);
    child.parent = this;
    this.childNodes.push(child);
    return child;
  }
  querySelector() { return this.description || null; }
  querySelectorAll() { return []; }
  remove() {
    if (this.parent) this.parent.childNodes = this.parent.childNodes.filter(child => child !== this);
  }
}
const root = new Element("root");
root.description = new Element("description");
const caption = new Element("caption");
const document = {
  createElementNS: (_, tag) => {
    const el = new Element(tag);
    if (tag === "svg") el.querySelector = () => el.childNodes[0] || null;
    return el;
  },
  querySelector: selector => selector === ".overlay-root" ? root
    : selector === ".overlay-description" ? root.description
    : selector === ".overlay-caption" ? caption
    : selector === ".overlay-annotations" ? root.childNodes.find(el => el.tag === "svg") : null,
};
const context = vm.createContext({document, overlayAnnotationRevision: -1,
  HelpieMarkPosition: require("../ui/focus-marks.js").markPosition,
  VISUAL_ANNOTATION_SCHEMA_VERSION: 1, setTimeout: () => 1, clearTimeout: () => {}});
vm.runInContext(code, context);
const monitor = {primary: true, left: 0, top: 0, width: 800, height: 450};
const payload = {schema_version: 1, revision: 1,
  frame: {bounds: [0, 0, 800, 450], width: 800, height: 450},
  items: [{kind: "underline", x1: .55, y1: .4, x2: .8, y2: .4}],
  visible_indices: [0], active_index: 0, segment: "The right slope is -3."};
context.updateOverlayAnnotations(payload, monitor);
assert.equal(caption.textContent, payload.segment);
assert.equal(caption.hidden, false);
assert.equal(root.description.textContent, "");
assert.ok(document.querySelector(".overlay-annotations"));
context.updateOverlayAnnotations({schema_version: 1, revision: 2, invalidated: true}, monitor);
assert.equal(caption.textContent, "The screen changed. Select the area again.");
assert.equal(document.querySelector(".overlay-annotations"), undefined);
context.clearOverlayAnnotations();
assert.equal(caption.hidden, true);
process.stdout.write("Overlay caption checks passed.\n");
