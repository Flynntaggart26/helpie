const assert = require('node:assert/strict');
const {taskStatus, createDesktopProgress} = require('../ui/desktop-progress.js');
assert.equal(taskStatus(1,3,'pause'),'Paused · 2/3');
assert.equal(taskStatus(0,2,'stop'),'Stopped · 1/2');
async function test_progress_controller() {
  const calls = [], renders = [], timers = [];
  const running = {task_id:'new',state:'running',index:0,total:2,name:'open_app',app:'Notepad'};
  const controller = createDesktopProgress({
    request: async (path, body) => {
      calls.push([path,body]);
      return {...running,state:'stopped'};
    },
    render: value => renders.push(value),
    schedule: fn => { timers.push(fn); return fn; },
    cancel: () => {},
    clear: () => {},
  });
  controller.update(running);
  await controller.stop('old');
  assert.equal(calls.length,0);
  await Promise.all([controller.stop('new'),controller.stop('new')]);
  assert.deepEqual(calls,[['/api/desktop/stop',{task_id:'new'}]]);
  await timers[0]();
  assert.equal(calls.length,1);
  assert.equal(renders.at(-1).state,'stopped');
}
async function test_desktop_progress_1() {
  const fs = require('node:fs'), vm = require('node:vm');
  class Element {
    constructor(tag = 'div') {
      this.tag = tag; this.children = []; this.events = {}; this.dataset = {};
      this.value = ''; this.hidden = false; this.disabled = false;
    }
    setAttribute() {}
    addEventListener(name, fn) { (this.events[name] ||= []).push(fn); }
    appendChild(child) {
      child.parent = this; this.children.push(child);
      if (this.tag === 'select' && this.children.length === 1) this.value = child.value;
    }
    append(...children) { children.forEach(child => this.appendChild(child)); }
    replaceChildren() { this.children = []; }
    get firstElementChild() { return this.children[0]; }
    remove() { this.parent.children = this.parent.children.filter(x => x !== this); }
    async fire(name, event = {}) {
      for (const fn of this.events[name] || []) await fn({preventDefault() {}, ...event});
    }
    click() { return this.fire('click'); }
  }
  const elements = new Map(), document = new Element();
  document.createElement = tag => new Element(tag);
  const $ = id => {
    if (!elements.has(id)) elements.set(id, new Element());
    return elements.get(id);
  };
  const calls = [], timers = [];
  let cleared = 0;
  const running = {task_id:'task', state:'running', index:0, total:1, name:'open_app', app:'Notepad'};
  const api = async (path, options) => {
    const body = JSON.parse(options.body);
    calls.push([path, body]);
    if (path.endsWith('/prepare')) return {token:'preview', preview:'1. Open Notepad'};
    if (path.endsWith('/confirm')) return running;
    if (path.endsWith('/stop')) return {...running, state:'stopped'};
    if (path.endsWith('/status')) return {state:'idle'};
    return {ok:true};
  };
  const source = fs.readFileSync(require.resolve('../ui/app.js'), 'utf8');
  const section = source.slice(source.indexOf('const desktopStepNames'), source.indexOf('async function inspectWindowControls'));
  const prepare = vm.runInNewContext(section + ';withWindowChecks', {});
  const draft = {name:'draft_text',args:{window:'Report',field:'Editor',text:'Test'}};
  const verified = {name:'verify_window',args:{name:'Report'}};
  assert.deepEqual(JSON.parse(JSON.stringify(prepare([draft]))),[verified,draft]);
  assert.equal(prepare([verified,draft]).length,2);
  const context = {$, document, api, HelpieTaskStatus: {taskStatus, createDesktopProgress},
    clearOverlayAnnotations: () => cleared++,
    setTimeout: fn => { timers.push(fn); return fn; }, clearTimeout: () => {}};
  vm.runInNewContext(section + ' initDesktopPlanUI();', context);
  await Promise.resolve();
  $('desktop-plan-steps').children[0].children[1].children[0].value = 'Notepad';
  await $('desktop-plan-form').fire('submit');
  assert.equal(calls.filter(([p]) => p.endsWith('/confirm')).length, 0);
  assert.equal($('desktop-plan-preview').textContent, '1. Open Notepad');
  await $('desktop-plan-cancel').click();
  assert.equal(calls.at(-1)[0], '/api/desktop-plans/cancel');
  await $('desktop-plan-form').fire('submit');
  await $('desktop-plan-confirm').click();
  assert.deepEqual(calls.at(-1), ['/api/desktop-plans/confirm', {token:'preview'}]);
  assert.equal($('desktop-task-bar').hidden, false);
  assert.match($('desktop-task-label').textContent, /Notepad.*1\/1/);
  await document.fire('keydown', {key:'Escape'});
  await $('desktop-task-stop').click();
  await timers[0]();
  assert.equal(calls.filter(([p]) => p === '/api/desktop/stop').length, 1);
  assert.equal(calls.filter(([p]) => p === '/api/desktop/status').length, 1);
  assert.equal(cleared, 1);
}
Promise.resolve().then(test_progress_controller).then(test_desktop_progress_1)
  .catch(error => { console.error(error); process.exitCode = 1; });
