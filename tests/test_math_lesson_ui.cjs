const assert = require("node:assert/strict");
const paper = require("../ui/note-card.js");

class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.attributes = {}; }
  appendChild(node) { this.children.push(node); return node; }
  append(...nodes) { nodes.forEach(node => this.appendChild(node)); }
  setAttribute(key, value) { this.attributes[key] = value; }
}
const doc = {createElement: tag => new Node(tag)};
const lesson = {kind:"math_lesson", expression:"2x+3=11", steps:[
  {equation:"2x = 8", why:"Subtract 3."},
  {equation:"x = 4", why:"Divide by 2."}
], answer:"x = 4", check:"11 = 11"};
const view = paper.render(doc, {title:"Math notebook", body:"", visual_items:[lesson]}, {});
const section = view.children[1];
const [problem, first, second, answer, check] = section.children;
assert.equal(problem.children[1].textContent, "2x+3=11");
assert.equal(first.children[1].children[0].textContent, "2x = 8");
view.setSpeechProgress({revision:1, scenes:[{visible:false, step_count:0}]});
assert.equal(section.hidden, true);
assert.equal(first.hidden, true);
view.setSpeechProgress({revision:2, scenes:[{visible:true, step_count:1}]});
assert.equal(first.hidden, false);
assert.equal(second.hidden, true);
assert.equal(answer.hidden, true);
view.setSpeechProgress({revision:3, scenes:[{visible:true, step_count:3}]});
assert.equal(answer.hidden, false);
assert.equal(check.hidden, true);
view.setSpeechProgress(null);
assert.equal(check.hidden, false);
assert.equal(answer.hidden, false);
console.log("Math lesson paper rendering passed.");
