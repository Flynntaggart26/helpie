const assert = require("node:assert/strict");
const {suggestion, createSuggestionView} = require("../ui/suggestion-view.js");
assert.equal(suggestion("lesson", true), "Review this step");
assert.equal(suggestion("lesson", false), null);
assert.equal(suggestion("unknown", true), null);
assert.equal(suggestion("saved_note", true), "Open note");

class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.parent = null; this.listeners = {}; }
  appendChild(node) { this.children.push(node); node.parent = this; return node; }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter(n => n !== this); this.parent = null; }
  addEventListener(name, callback) { this.listeners[name] = callback; }
  click() { this.listeners.click?.(); }
}
function fixture() {
  const doc = {activeElement: {}, createElement: tag => new Element(tag)};
  const state = {enabled: true, thread: "a", actions: [], off: 0};
  const view = createSuggestionView(doc, () => state, action => state.actions.push(action), () => state.off++);
  const row = new Element("div");
  const user = {role:"user", turn:1, thread:"a"};
  const reply = {role:"assistant", turn:1, thread:"a", response_id:"r"};
  const event = {type:"suggestion", turn:1, thread:"a", response_id:"r", kind:"lesson"};
  view.message(user, null); view.message(reply, row);
  return {doc, state, view, row, user, reply, event};
}
function test_suggestion_view_1() {
  const {state, view, row, event, reply} = fixture();
  view.show({...event, turn:2}); assert.equal(row.children.length, 0);
  view.show({...event, thread:"b"}); assert.equal(row.children.length, 0);
  view.show({...event, response_id:"other"}); assert.equal(row.children.length, 0);
  view.message({...reply, role:"user", turn:2}, null);
  view.message({...reply, role:"user", turn:1}, null);
  view.message(reply, row);
  view.show(event); assert.equal(row.children.length, 0);
  state.thread = "b"; view.show(event); assert.equal(row.children.length, 0);
}
function test_suggestion_view_2() {
  const {doc, state, view, row, event} = fixture();
  const focus = doc.activeElement;
  view.show(event);
  const buttons = row.children[0].children;
  assert.equal(buttons[0].textContent, "Review this step");
  let prevented = false;
  buttons[1].listeners.mousedown({preventDefault() { prevented = true; }});
  assert.equal(prevented, true);
  buttons[1].click();
  assert.equal(row.children.length, 0);
  assert.equal(doc.activeElement, focus);
  assert.equal(state.actions.length, 0); assert.equal(state.off, 0);
  view.show(event); assert.equal(row.children.length, 0);
  const second = fixture();
  second.view.show(second.event); second.row.children[0].children[2].click();
  assert.equal(second.state.off, 1); assert.equal(second.state.actions.length, 0);
}
function test_opt_in_and_actions() {
  const {state, view, row, event} = fixture();
  state.enabled = false; view.show(event); assert.equal(row.children.length, 0);
  state.enabled = true; view.show(event);
  row.children[0].children[0].click();
  assert.deepEqual(state.actions, [{kind:"lesson", response_id:"r"}]);
  view.clear(); view.show(event); assert.equal(row.children.length, 0);
}
function test_real_event_wiring() {
  const fs = require("node:fs"), vm = require("node:vm");
  const messages = new Element("div");
  const doc = {
    createElement: tag => new Element(tag),
    getElementById: id => id === "messages" ? messages : null,
  };
  const context = vm.createContext({document:doc, window:{addEventListener() {}},
    HelpieSuggestion:require("../ui/suggestion-view.js")});
  vm.runInContext(fs.readFileSync(require.resolve("../ui/app.js"), "utf8"), context);
  vm.runInContext('state.currentChat = "a"; state.settings.suggest_next = true;' +
    'handleEvent({type:"message",role:"user",text:"question",turn:1,thread:"a"});' +
    'handleEvent({type:"message",role:"assistant",text:"answer",turn:1,thread:"a",response_id:"r"});' +
    'handleEvent({type:"suggestion",kind:"lesson",turn:1,thread:"a",response_id:"r"});', context);
  assert.equal(messages.children[1].children[1].className, "next-suggestion");
  vm.runInContext('handleEvent({type:"message",role:"user",text:"next",turn:2,thread:"a"});' +
    'handleEvent({type:"suggestion",kind:"lesson",turn:1,thread:"a",response_id:"r"});', context);
  assert.equal(messages.children[1].children.length, 1);
}
test_suggestion_view_1(); test_suggestion_view_2(); test_opt_in_and_actions();
test_real_event_wiring();

{
  const {state, view, row, event} = fixture();
  const saved = {...event, kind:"saved_note", note_id:"a".repeat(32)};
  view.show({...saved, note_id:"invalid"});
  assert.equal(row.children.length, 0);
  view.show({...saved, thread:"other"});
  assert.equal(row.children.length, 0);
  view.show(saved);
  assert.equal(row.children[0].children[0].textContent, "Open note");
  row.children[0].children[0].click();
  assert.deepEqual(state.actions, [{kind:"saved_note", response_id:"r", note_id:"a".repeat(32), thread:"a"}]);
}

async function test_close_and_reopen_wiring() {
  const fs = require("node:fs"), vm = require("node:vm");
  const messages = new Element("div");
  const win = {addEventListener() {}};
  const doc = {createElement: tag => new Element(tag),
    getElementById: id => id === "messages" ? messages : null};
  let finish;
  const hold = new Promise(resolve => { finish = resolve; });
  const context = vm.createContext({document:doc, window:win, hold,
    HelpieSuggestion:require("../ui/suggestion-view.js")});
  const source = fs.readFileSync(require.resolve("../ui/app.js"), "utf8");
  assert.match(source, /close\.onclick = closeChatPanel/);
  vm.runInContext(source, context);
  const run = code => vm.runInContext(code, context);
  run('api = async (path, options) => { if (path !== "/api/window" || JSON.parse(options.body).target !== "hide-chat") throw Error(); return hold; };' +
    'state.currentChat = "a"; state.settings.suggest_next = true;' +
    'handleEvent({type:"message",role:"user",text:"q",turn:1,thread:"a"});' +
    'handleEvent({type:"message",role:"assistant",text:"a",turn:1,thread:"a",response_id:"r"});' +
    'handleEvent({type:"suggestion",kind:"lesson",turn:1,thread:"a",response_id:"r"});');
  assert.equal(messages.children[1].children.length, 2);
  const closing = run("closeChatPanel()");
  assert.equal(messages.children[1].children.length, 1);
  run('handleEvent({type:"message",role:"user",text:"q2",turn:2,thread:"a"});' +
    'handleEvent({type:"message",role:"assistant",text:"a2",turn:2,thread:"a",response_id:"r2"});' +
    'handleEvent({type:"suggestion",kind:"lesson",turn:2,thread:"a",response_id:"r2"});');
  assert.equal(messages.children[3].children.length, 1);
  finish({ok:true}); await closing;
  win.helpieChatReopened();
  run('handleEvent({type:"suggestion",kind:"lesson",turn:2,thread:"a",response_id:"r2"});');
  assert.equal(messages.children[3].children.length, 1);
  run('handleEvent({type:"message",role:"user",text:"q3",turn:3,thread:"a"});' +
    'handleEvent({type:"message",role:"assistant",text:"a3",turn:3,thread:"a",response_id:"r3"});' +
    'handleEvent({type:"suggestion",kind:"lesson",turn:3,thread:"a",response_id:"r3"});');
  assert.equal(messages.children[5].children.length, 2);
}
test_close_and_reopen_wiring().catch(error => { console.error(error); process.exitCode = 1; });
