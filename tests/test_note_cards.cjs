const assert = require("node:assert/strict");
const paper = require("../ui/note-card.js");
class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.attributes = {}; }
  appendChild(node) { this.children.push(node); return node; }
  setAttribute(key, value) { this.attributes[key] = value; }
  removeAttribute(key) { delete this.attributes[key]; }
}
const doc = {createElement: tag => new Node(tag), importNode: node => node};
global.DOMParser = class {
  parseFromString() { const svg = new Node("svg"); svg.localName = "svg";
    return {documentElement: svg, querySelector: () => null}; }
};
const tools = {build: () => "<svg/>"};
const card = {id:"one", title:"<Title>", body:"- First\n- Second\n- <script>bad</script>",
  visual_items:[{kind:"equation", text:"x = 4"}, {kind:"graph", expression:"x^2"}]};
const view = paper.render(doc, card, tools);
assert.equal(view.children[0].textContent, "<Title>");
assert.equal(view.children[1].tag, "ul");
assert.equal(view.children[1].children.length, 3);
assert.equal(view.children[1].children[2].textContent, "<script>bad</script>");
assert.equal(view.children[2].textContent, "x = 4");
assert.equal(view.children[3].tag, "figure");
const other = paper.render(doc, {...card, id:"two"}, tools);
assert.notEqual(view, other);
assert.deepEqual(paper.blocks("1. One\n2. Two").map(b => b.kind), ["bullet", "bullet"]);
const svg = paper.exportSvg("<svg/>", "<title>", "<script>&", 400, 240);
assert.ok(svg.includes("&lt;script&gt;&amp;"));
assert.ok(!svg.includes("<script>"));
console.log("Paper card rendering tests passed.");
