const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('ui/app.js', 'utf8');
const start = source.indexOf('function applyChatSelection(');
const end = source.indexOf('function showChat(', start);
assert.ok(start >= 0 && end > start);
const calls = [];
const state = {currentChat: 'deleted'};
const apply = vm.runInNewContext(source.slice(start, end) + '\napplyChatSelection', {
  state, streamView: {reset: n => calls.push(['reset', n]), resume: () => calls.push(['resume'])},
  nextSuggestion: {clear: () => {}}, loadChatRecall: () => {},
  $: () => ({set innerHTML(v) { calls.push(['clear', v]); }}),
  addMessage: (role, text) => calls.push([role, text]), setStatus: () => {},
  chatSelectionAfter: 0,
});
apply({id:'survivor', messages:[{role:'user', text:'saved'}]}, 42);
assert.equal(state.currentChat, 'survivor');
assert.deepEqual(calls, [['reset',42],['resume'],['clear',''],['user','saved']]);
console.log('Chat selection tests passed.');
