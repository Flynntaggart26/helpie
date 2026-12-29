"use strict";
const assert = require("node:assert/strict");
const {taskStatus, createDesktopProgress} = require("../ui/desktop-progress.js");

class Clock {
  constructor() { this.jobs = new Map(); this.next = 0; }
  schedule(fn) { const id = ++this.next; this.jobs.set(id, fn); return id; }
  cancel(id) { this.jobs.delete(id); }
  async tick() {
    const [id, fn] = this.jobs.entries().next().value;
    this.jobs.delete(id);
    await fn();
  }
}
class Element {
  constructor() { this.textContent = ""; this.clears = 0; }
  render(task) {
    this.textContent = taskStatus(task.index, task.total, task.state) + " · " + task.message;
  }
}
const deferred = () => {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return {promise, resolve, reject};
};
const running = {task_id: "one", state: "running", index: 1, total: 3, message: "Verifying the result."};

async function main() {
  assert.equal(taskStatus(1, 3, "paused"), "Paused · 2/3");
  const clock = new Clock(), element = new Element(), calls = [];
  let response = deferred();
  const controller = createDesktopProgress({
    request: (path, body) => { calls.push([path, body]); return response.promise; },
    render: task => element.render(task),
    schedule: fn => clock.schedule(fn), cancel: id => clock.cancel(id),
    clear: () => element.clears++,
  });
  controller.update(running);
  assert.match(element.textContent, /Running · 2\/3.*Verifying/);
  const polling = clock.tick();
  const stopping = controller.stop("one");
  assert.match(element.textContent, /Stopping/);
  assert.equal(element.clears, 1);
  assert.deepEqual(calls[1], ["/api/desktop/stop", {task_id: "one"}]);
  response.resolve({...running, state: "stopped", message: "Stopped."});
  await Promise.all([polling, stopping]);
  assert.match(element.textContent, /Stopped/);
  assert.equal(element.clears, 1);
  assert.equal(clock.jobs.size, 0);

  response = deferred();
  controller.update({...running, task_id: "two"});
  const oldStop = controller.stop("two");
  controller.update({...running, task_id: "three"});
  response.resolve({...running, task_id: "two", state: "stopped"});
  await oldStop;
  assert.equal(controller.get().task_id, "three");
  assert.equal(clock.jobs.size, 1);
  response = deferred();
  const nextPoll = clock.tick();
  response.resolve({...running, task_id: "three", state: "paused", message: "Result unverified."});
  await nextPoll;
  assert.match(element.textContent, /Paused.*Result unverified/);
  assert.equal(element.clears, 3);
  assert.equal(clock.jobs.size, 0);
}
main().catch(error => { console.error(error); process.exitCode = 1; });
