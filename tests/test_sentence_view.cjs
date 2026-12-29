const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('ui/app.js', 'utf8');
const start = source.indexOf('function createStreamView(');
const end = source.indexOf('const streamView =', start);
assert.ok(start >= 0 && end > start);
const createStreamView = vm.runInNewContext(source.slice(start, end) + '\ncreateStreamView');
const rows = [];
let clock = 0;
const view = createStreamView({
  thread: () => 'chat',
  create: () => {
    const body = {textContent: ''};
    const row = {querySelector: () => body, removed: false};
    rows.push(row);
    return row;
  },
  finish: () => {},
  remove: row => { row.removed = true; },
});
const events = [
  [0, () => view.chunk({turn: 'one', seq: 1, text: '3.14', thread: 'chat'})],
  [50, () => view.chunk({turn: 'one', seq: 2, text: ' tamam. ', thread: 'chat'})],
  [100, () => view.chunk({turn: 'one', seq: 3, text: 'Next sentence', thread: 'chat'})],
  [101, () => view.complete({stream_turn: 'one', thread: 'chat', text: '3.14 tamam. Next sentence'})],
];
for (const [at, run] of events) {
  assert.ok(at >= clock);
  clock = at;
  run();
}
assert.equal(rows.length, 1);
assert.equal(rows[0].querySelector('.body').textContent, '3.14 tamam. Next sentence');
view.chunk({turn: 'two', seq: 1, text: 'First. Pending', thread: 'chat'});
view.cancel({turn: 'two'});
view.chunk({turn: 'two', seq: 2, text: ' late.', thread: 'chat'});
assert.equal(rows[1].removed, true);
assert.equal(rows.length, 2);
console.log('Sentence view tests passed.');
