const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../ui/app.js'), 'utf8');
const start = source.indexOf('function recordUiFeedback(');
assert.notEqual(start, -1, 'UI feedback diagnostic is missing');
const end = source.indexOf('\nfunction ', start + 1);
const entries = [];
const performance = {
  now: () => 125,
  clearMeasures: name => entries.push(['clear', name]),
  measure: (name, options) => entries.push(['measure', name, options]),
};
vm.runInNewContext(source.slice(start, end) + '\nrecordUiFeedback(100)', {performance});
assert.equal(entries[0][1], 'helpie-ui-feedback');
assert.equal(entries[1][1], 'helpie-ui-feedback');
assert.equal(entries[1][2].start, 100);
assert.equal(entries[1][2].end, 125);
assert.deepEqual(Object.keys(entries[1][2]).sort(), ['end', 'start']);
assert.match(source, /requestAnimationFrame\(\(\) => \{ recordUiFeedback\(submittedAt\)/);
