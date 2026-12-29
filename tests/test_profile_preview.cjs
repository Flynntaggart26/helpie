const assert = require('node:assert/strict');
const {reduceMotion, mount, applyPresentation} = require('../ui/profile-preview.js');

function fixture() {
  const node = (dataset = {}) => ({dataset, attributes:{}, listeners:{},
    setAttribute(key, value) { this.attributes[key] = value; },
    addEventListener(key, fn) { this.listeners[key] = fn; },
    click() { this.listeners.click?.(); }
  });
  const fields = {level:['standard','beginner','advanced'], detail:['guided','brief'],
    paper:['lined','sticky'], motion:['system','reduced']};
  const buttons = Object.entries(fields).flatMap(([field, values]) =>
    values.map(value => node({learningField:field, value})));
  const root = {dataset:{}, classList:{toggle(name, value) { this[name] = value; }}};
  const nodes = {'learning-preview':node(), 'learning-cancel':node(), 'learning-reset':node()};
  const media = {matches:false, listeners:{}, addEventListener(k, f) {this.listeners[k] = f;},
    change(value) {this.matches = value; this.listeners.change?.();}};
  const doc = {documentElement:root, defaultView:{matchMedia:() => media},
    getElementById:id => nodes[id], querySelectorAll:() => buttons};
  return {doc, nodes, buttons, media, root,
    click:(field,value) => buttons.find(b => b.dataset.learningField === field && b.dataset.value === value).click()};
}

assert.equal(reduceMotion('system', true), true);
assert.equal(reduceMotion('reduced', false), true);
assert.equal(reduceMotion('system', false), false);

function test_profile_preview_1() {
  const f = fixture(), ui = mount(f.doc);
  ui.load({motion:'system'});
  f.media.change(true);
  assert.equal(f.root.classList['helpie-reduced-motion'], true);
  assert.equal(f.nodes['learning-preview'].dataset.motion, 'reduced');
  f.media.change(false);
  assert.equal(f.root.classList['helpie-reduced-motion'], false);
}
function test_profile_preview_2() {
  const f = fixture(), ui = mount(f.doc);
  let writes = 0;
  const saved = {level:'beginner', detail:'brief', paper:'sticky', motion:'system'};
  ui.load(saved);
  f.click('paper','lined');
  assert.equal(f.nodes['learning-preview'].dataset.paper, 'lined');
  f.nodes['learning-cancel'].click();
  assert.equal(writes, 0);
  assert.deepEqual(ui.value(), saved);
  assert.equal(f.nodes['learning-preview'].dataset.paper, 'sticky');
  f.click('paper','lined');
  const patch = ui.value(); writes++; ui.load(patch);
  assert.equal(writes, 1);
  ui.cancel();
  assert.equal(f.buttons.find(b => b.dataset.learningField === 'paper' && b.dataset.value === 'lined').attributes['aria-pressed'], 'true');
  f.nodes['learning-reset'].click();
  assert.deepEqual(ui.value(), {level:'standard', detail:'guided', paper:'lined', motion:'system'});
  assert.equal(writes, 1);
}
test_profile_preview_1();
test_profile_preview_2();
const f = fixture();
applyPresentation(f.doc, {paper:'sticky', motion:'reduced', screen_context_consent:true}, false);
assert.equal(f.root.dataset.paper, 'sticky');
assert.equal(f.root.classList['helpie-reduced-motion'], true);
console.log('Profile preview contracts passed.');

// Exercise the real Settings load and save handlers with a synthetic DOM and API.
async function test_settings_integration() {
  const fs = require('node:fs');
  const vm = require('node:vm');
  const source = fs.readFileSync(require.resolve('../ui/app.js'), 'utf8');
  const extract = (start, end) => source.slice(source.indexOf(start), source.indexOf(end, source.indexOf(start)));
  const f = fixture(), preview = mount(f.doc);
  const elements = new Map();
  const get = id => {
    if (!elements.has(id)) elements.set(id, {value:'', checked:false, style:{}});
    return elements.get(id);
  };
  const saved = {level:'beginner', detail:'brief', paper:'sticky', motion:'system'};
  const state = {settings:{teaching_v1:saved}, mics:[], voices:[], languages:[]};
  const writes = [];
  const context = vm.createContext({
    $:get, state, learningPreview:preview, voiceSelectionPending:Promise.resolve(),
    fillSelect(element, options, selected) { element.value = String(selected ?? ''); },
    applyTheme() {}, updateVoiceOutputStatus() {}, renderPlugins() {},
    resetOllamaModels() {}, refreshOllamaStatus() {},
    providerChip:() => ({on:false, label:'commands only'}), nextSuggestion:{clear() {}},
    toast() {}, setTimeout() {},
    api:async (path, options) => {
      assert.equal(path, '/api/settings');
      const patch = JSON.parse(options.body);
      writes.push(patch);
      return {settings:patch};
    }
  });
  vm.runInContext(extract('function renderMicrophones(', 'async function loadMicrophones()') +
    extract('function applySettings()', 'let ollamaStatusTimer') +
    extract('async function saveSettings()', 'let screenRegionImage'), context);
  context.applySettings();
  f.click('paper','lined');
  f.nodes['learning-cancel'].click();
  assert.equal(writes.length, 0);
  assert.deepEqual(preview.value(), saved);
  f.click('paper','lined');
  await context.saveSettings();
  assert.equal(writes.length, 1);
  assert.deepEqual(writes[0].teaching_v1, {...saved, paper:'lined'});
  context.applySettings();
  assert.equal(f.buttons.find(b => b.dataset.learningField === 'paper' && b.dataset.value === 'lined').attributes['aria-pressed'], 'true');
  f.nodes['learning-reset'].click();
  f.nodes['learning-cancel'].click();
  assert.equal(writes.length, 1);
  assert.equal(preview.value().paper, 'lined');
}
test_settings_integration().catch(error => { console.error(error); process.exitCode = 1; });
