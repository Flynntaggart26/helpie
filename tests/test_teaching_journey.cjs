const assert = require("node:assert/strict");
const paper = require("../ui/note-card.js");

class Node {
  constructor(tag) { this.tag = tag; this.children = []; }
  appendChild(node) { this.children.push(node); return node; }
  append(...nodes) { nodes.forEach(node => this.appendChild(node)); }
  setAttribute(key, value) { this[key] = value; }
}
const doc = {createElement: tag => new Node(tag)};
const diagram = new Node("figure");
diagram.setSpeechProgress = state => { diagram.progress = state; };
global.HelpieNote2d = {mount: () => diagram};
const lesson = {kind:"math_lesson", expression:"(3)*(4)/2",
  geometry_request:"Find the area of a right triangle with legs 3 and 4",
  area_unit:"square units", steps:[{equation:"a = 3, b = 4", why:"Use the legs."}],
  answer:"6", check:"6 × 2 = 12."};
const view = paper.render(doc, {title:"Triangle", visual_items:[lesson, {kind:"scene2d", scene:{}}]}, {});
const section = view.children[1];
assert.equal(section.children[0].children[1].textContent, lesson.geometry_request);
assert.equal(section.children[2].children[1].textContent, "6 square units");
view.setLessonPosition({mode:"pause", index:2});
assert.deepEqual(diagram.progress, {step_count:3});
view.setLessonPosition({mode:"pause", index:0});
assert.deepEqual(diagram.progress, {step_count:1});
view.setLessonPosition({mode:"done", index:2});
assert.equal(diagram.progress, null);
delete global.HelpieNote2d;
console.log("Geometry lesson positioning passed.");
