const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync("ui/app.js", "utf8");
const code = source.slice(source.indexOf("let chatRecall ="), source.indexOf("function renderRecent("));
const nodes = {
  "chat-recalled-lesson": {hidden: true},
  "chat-recalled-title": {textContent: ""}
};
const state = {currentChat: "a"};
const calls = [];
let release;
const context = vm.createContext({
  state, encodeURIComponent, $: id => nodes[id], toast() {},
  api: async (path, options) => {
    calls.push({path, options});
    if (path.endsWith("=a")) return new Promise(resolve => { release = resolve; });
    if (path.endsWith("=b")) return {note: {id: "nb", title: "Second"}};
    return {ok: true};
  }
});
vm.runInContext(code, context);
(async () => {
  const pending = vm.runInContext("loadChatRecall()", context);
  state.currentChat = "b";
  await vm.runInContext("loadChatRecall()", context);
  release({note: {id: "na", title: "First"}});
  await pending;
  assert.equal(nodes["chat-recalled-title"].textContent, "Saved lesson: Second");
  await vm.runInContext('chatRecallAction("reopen")', context);
  assert.deepEqual(JSON.parse(calls.at(-1).options.body), {thread: "b", note_id: "nb"});
  state.currentChat = null;
  await vm.runInContext("loadChatRecall()", context);
  assert.equal(nodes["chat-recalled-lesson"].hidden, true);
})().catch(error => { console.error(error); process.exitCode = 1; });
