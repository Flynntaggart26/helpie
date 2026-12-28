const assert = require("node:assert/strict");
const paper = require("../ui/note-card.js");
class Node {
  constructor(tag) { this.tag = tag; this.children = []; }
  appendChild(node) { this.children.push(node); return node; }
}
const doc = {createElement: tag => new Node(tag)};
const mount = () => {
  const node = new Node("figure");
  node.setSpeechProgress = value => { node.progress = value; };
  return node;
};
globalThis.HelpieNote2d = {mount};
globalThis.HelpieNote3d = {mount};
const card = {title:"Example", body:"Explanation", visual_items:[
  {kind:"scene2d", scene:{}}, {kind:"scene3d", scene:{}}
]};
const initial = {revision:0, done:false, scenes:[
  {visible:false, labels:[], active:[]}, {visible:false, labels:[], active:[]}
]};
const view = paper.render(doc, card, null, initial);
const [two, three] = view.children.slice(-2);
assert.equal(two.hidden, true);
assert.equal(three.hidden, true);
const next = {revision:1, done:false, scenes:[
  {visible:true, labels:[0], active:[0]}, {visible:true, labels:[1], active:[1]}
]};
view.setSpeechProgress(next);
assert.equal(two.hidden, false);
assert.deepEqual(two.progress.active, [0]);
assert.deepEqual(three.progress.active, [1]);
view.setSpeechProgress(null);
assert.equal(two.hidden, false);
assert.equal(two.progress, null);
assert.equal(three.progress, null);
console.log("Speech synchronized paper tests passed.");
