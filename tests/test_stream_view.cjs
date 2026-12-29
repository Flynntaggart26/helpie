const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('ui/app.js', 'utf8');
const start = source.indexOf('function createStreamView(');
const end = source.indexOf('const streamView =', start);
assert.ok(start >= 0 && end > start);
const createStreamView = vm.runInNewContext(source.slice(start, end) + '\ncreateStreamView');
let thread = 'a', now = 0;
const rows = [], finished = [];
const view = createStreamView({
  thread: () => thread,
  create: () => {
    const body = {textContent: ''};
    const row = {querySelector: () => body, removed: false};
    rows.push(row);
    return row;
  },
  finish: (row, event) => finished.push([row, event.response_id]),
  remove: row => { row.removed = true; },
});
const chunk = (turn, seq, text, owner = thread) => view.chunk({turn, seq, text, thread: owner});
// Replay queued events using a deterministic clock.
const events = [[0, () => chunk('t', 1, '<b>')], [50, () => chunk('t', 2, 'ç')],
  [51, () => chunk('t', 2, 'duplicate')]];
for (const [at, run] of events) { now = at; run(); }
assert.equal(rows.length, 1);
assert.equal(rows[0].querySelector('.body').textContent, '<b>ç');
view.complete({stream_turn: 't', thread: 'a', text: 'Final', response_id: 'r'});
assert.equal(rows[0].querySelector('.body').textContent, 'Final');
assert.equal(finished.length, 1);
chunk('t', 3, 'late');
chunk('u', 1, 'draft');
view.cancel({turn: 'u'});
chunk('u', 2, 'late');
assert.equal(rows[1].removed, true);
chunk('v', 1, 'old');
view.reset();
chunk('v', 2, 'late');
thread = 'b';
view.resume();
chunk('w', 1, 'stale', 'a');
assert.equal(rows.length, 3);
assert.equal(rows[2].removed, true);
chunk('x', 1, 'new');
assert.equal(rows[3].querySelector('.body').textContent, 'new');
view.reset(100);
view.resume();
view.chunk({id: 99, turn: 'late-unseen', seq: 1, text: 'late', thread: 'b'});
assert.equal(rows.length, 4);
view.chunk({id: 101, turn: 'fresh', seq: 1, text: 'fresh', thread: 'b'});
assert.equal(rows.length, 5);
console.log('Stream view tests passed.');
