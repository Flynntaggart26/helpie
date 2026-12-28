const assert = require("node:assert/strict");
const {lessonCommand} = require("../ui/lesson-controls.js");
assert.equal(lessonCommand("Burayı anlamadım"), "explain");
assert.equal(lessonCommand("pause"), "pause");
assert.equal(lessonCommand("pause music"), null);

class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.attributes = {}; this.events = {}; this.classList = {add() {}}; }
  appendChild(node) { this.children.push(node); return node; }
  append(...nodes) { nodes.forEach(n => this.appendChild(n)); }
  insertBefore(node, before) {
    const at = this.children.indexOf(before);
    this.children.splice(at < 0 ? 0 : at, 0, node);
    return node;
  }
  get firstChild() { return this.children[0]; }
  querySelectorAll(selector) {
    return this.children.flatMap(n => [
      ...(n.className === selector.slice(1) ? [n] : []), ...n.querySelectorAll(selector)
    ]);
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  setAttribute(k,v) { this.attributes[k] = v; }
  addEventListener(k,fn) { this.events[k] = fn; }
  async click() { return this.events.click?.({target:this}); }
}
const doc = {createElement: tag => new Node(tag)};
const {mountLessonControls} = require("../ui/lesson-controls.js");
const item = {expression:"2x+3=11", steps:[{equation:"2x=8",why:"Subtract 3."}], answer:"x=4",check:"11=11"};
async function test_lesson_controls_1() {
  const sent = [];
  const controls = mountLessonControls(doc, item, async (command, state) => {
    sent.push([command,state.epoch]); return {...state, epoch:state.epoch+1, mode:"pause"};
  });
  controls.update({index:0,epoch:3,mode:"play",total:3});
  await controls.command(lessonCommand("Burayı anlamadım"));
  assert.deepEqual(sent, [["explain",3]]);
  assert.match(controls.node.children[2].textContent, /2x=8.*Subtract 3/);
}
async function test_lesson_controls_2() {
  assert.equal(lessonCommand("What is the weather?"), null);
  assert.equal(lessonCommand("müziği duraklat"), null);
  assert.equal(lessonCommand("geri dön"), "back");
  assert.equal(lessonCommand("devam et"), "play");
}
async function test_offline_and_pending_controls() {
  let resolve, count = 0;
  const controls = mountLessonControls(doc, item, () => {
    count++;
    return new Promise(done => { resolve = done; });
  });
  controls.update({index:0,epoch:1,mode:"pause",total:3}, true);
  const back = controls.command("back");
  await controls.command("stop");
  assert.equal(count, 1);
  resolve({index:0,epoch:1,mode:"pause",total:3});
  await back;
  const offline = mountLessonControls(doc, item, async () => { throw Error("offline"); });
  offline.update({index:0,epoch:1,mode:"pause",total:3});
  await offline.command("explain");
  assert.match(offline.node.children[2].textContent, /2x=8.*Subtract 3/);
}
async function test_real_paper_controls() {
  const paper = require("../ui/note-card.js");
  const body = new Node("body");
  const fakeDoc = {...doc, body, documentElement:new Node("html"), addEventListener() {}};
  const originalTimeout = global.setTimeout, originalClear = global.clearTimeout;
  global.setTimeout = () => 1;
  global.clearTimeout = () => {};
  const calls = [];
  let state = {index:0, epoch:2, mode:"play", total:3};
  try {
    await paper.start("card", async (path, options) => {
      calls.push([path, options && JSON.parse(options.body)]);
      if (path === "/api/note-cards/card") return {
        card:{title:"Math", visual_items:[{kind:"math_lesson", ...item}]},
        lesson:state, progress:{revision:1, scenes:[{visible:true,step_count:1}]}
      };
      if (path === "/api/lesson/control") {
        const {command, epoch, card_id} = JSON.parse(options.body);
        assert.equal(epoch, state.epoch); assert.equal(card_id, "card");
        state = {...state, epoch:epoch+1, mode:command === "stop" ? "stop" : "pause",
          ...(command === "explain" ? {explanation:"2x=8 · Subtract 3."} : {})};
        return {lesson:state};
      }
      throw Error("Unexpected request");
    }, fakeDoc);
    const buttons = body.querySelector(".lesson-buttons").children;
    await buttons[3].click();
    assert.equal(calls[1][1].command, "explain");
    assert.match(body.querySelector(".lesson-explanation").textContent, /Subtract 3/);
    await buttons[4].click();
    assert.equal(calls[2][1].command, "stop");
    assert.equal(body.querySelector(".lesson-controls").hidden, true);
  } finally { global.setTimeout = originalTimeout; global.clearTimeout = originalClear; }
}
(async () => {
  await test_lesson_controls_1(); await test_lesson_controls_2();
  await test_offline_and_pending_controls(); await test_real_paper_controls();
  console.log("Lesson controls passed.");
})().catch(e => { console.error(e); process.exitCode=1; });
