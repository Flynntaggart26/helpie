const assert = require("node:assert/strict");
const {createCardRevisionGuard} = require("../ui/lesson-controls.js");
const {createSuggestionView} = require("../ui/suggestion-view.js");

let now = 1000;
const guard = createCardRevisionGuard(() => now);
assert.equal(guard.accepts("a", 1), true);
guard.invalidate("a", 1);
assert.equal(guard.accepts("a", 1), false);
assert.equal(guard.accepts("b", 1), true);
assert.equal(guard.accepts("a", true), false);

class Element {
  constructor() { this.children = []; this.listeners = {}; }
  appendChild(node) { this.children.push(node); node.parent = this; }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter(n => n !== this); }
  addEventListener(name, callback) { this.listeners[name] = callback; }
}
const doc = {createElement: () => new Element()};
const state = {enabled: true, thread: "a"};
const actions = [];
const view = createSuggestionView(doc, () => state, action => actions.push(action), () => {}, () => now);
const row = new Element();
const event = {kind: "lesson", thread: "a", turn: 1, response_id: "r", card_id: "card", revision: 1};
view.message({role: "user", thread: "a", turn: 1});
view.message({role: "assistant", thread: "a", turn: 1, response_id: "r"}, row);
view.show(event);
assert.equal(row.children.length, 1);
const oldButton = row.children[0].children[0];
view.invalidate({card_id: "card", revision: 1});
assert.equal(row.children.length, 0);
oldButton.listeners.click();
assert.equal(actions.length, 0);
view.show(event);
assert.equal(row.children.length, 0);
view.show({...event, card_id: "fresh"});
assert.equal(row.children.length, 1);
row.children[0].children[0].listeners.click();
assert.deepEqual(actions, [{kind: "lesson", response_id: "r", card_id: "fresh", revision: 1}]);
now += 3600001;
assert.equal(guard.accepts("b", 1), false);

// Replay the actual event handler with a synthetic document.
const fs = require("node:fs");
const vm = require("node:vm");
const messages = new Element();
const docApp = {createElement: () => new Element(), getElementById: id => id === "messages" ? messages : null};
const context = vm.createContext({document: docApp, window: {addEventListener() {}},
  HelpieSuggestion: require("../ui/suggestion-view.js")});
vm.runInContext(fs.readFileSync(require.resolve("../ui/app.js"), "utf8"), context);
vm.runInContext(`
  state.currentChat = "a";
  state.settings.suggest_next = true;
  handleEvent({type:"message",role:"user",text:"question",turn:1,thread:"a"});
  handleEvent({type:"message",role:"assistant",text:"answer",turn:1,thread:"a",response_id:"r"});
  handleEvent({type:"suggestion",kind:"lesson",turn:1,thread:"a",response_id:"r",card_id:"card",revision:1});
`, context);
assert.equal(messages.children[1].children.length, 2);
vm.runInContext(`
  handleEvent({type:"card_invalidated",card_id:"card",revision:1});
  handleEvent({type:"suggestion",kind:"lesson",turn:1,thread:"a",response_id:"r",card_id:"card",revision:1});
`, context);
assert.equal(messages.children[1].children.length, 1);
