const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

async function testReconnect() {
  const timers = [], requests = [];
  let eventFailures = 2, healthFailures = 6;
  const document = {querySelector: selector => ({content:
    selector.includes("helpie-retry-delays") ? "500,1000,2000,4000,8000" : "synthetic-token"
  })};
  const context = vm.createContext({
    document, window: {addEventListener() {}},
    HelpieSuggestion: require("../ui/suggestion-view.js"),
    setTimeout: (fn, delay) => { timers.push({fn, delay}); },
    fetch: async (path, options) => {
      const method = options.method || "GET";
      requests.push({path, method});
      if (method === "POST") throw Error("response lost");
      if (path.startsWith("/api/events") && eventFailures-- > 0) throw Error("offline");
      if (path === "/api/health" && healthFailures-- > 0) throw Error("offline");
      return {ok: true, json: async () => path === "/api/health" ? {ok: true} : {events: []}};
    },
  });
  vm.runInContext(fs.readFileSync(require.resolve("../ui/app.js"), "utf8"), context);
  // A user command is submitted once. Recovery must never submit it again.
  await assert.rejects(vm.runInContext('api("/api/ask", {method:"POST", body:"synthetic"})', context));
  await vm.runInContext("poll()", context);
  const tick = async expected => {
    assert.ok(timers.length);
    const timer = timers.shift();
    assert.equal(timer.delay, expected);
    await timer.fn();
  };
  await tick(500);
  await tick(1000);
  await tick(2000);
  await tick(4000);
  await tick(8000);
  await tick(8000);
  await tick(8000);
  await tick(0);
  // A second disconnect starts its backoff at 500 ms.
  await tick(500);
  assert.equal(requests.filter(r => r.method === "POST").length, 1);
  assert.deepEqual(requests.slice(2, 9).map(r => r.path), Array(7).fill("/api/health"));
}
testReconnect().catch(error => { console.error(error); process.exitCode = 1; });

async function testRestart() {
  const source = fs.readFileSync(require.resolve("../ui/app.js"), "utf8");
  function page(session, serverSession, forbidden = false) {
    const timers = [], requests = [];
    let reloads = 0;
    const document = {querySelector: selector => ({content:
      selector.includes("helpie-session") ? session :
      selector.includes("helpie-retry-delays") ? "500,1000,2000,4000,8000" : "synthetic-token"
    })};
    const context = vm.createContext({
      document, window: {addEventListener() {}, location: {reload() { reloads++; }}},
      HelpieSuggestion: require("../ui/suggestion-view.js"),
      setTimeout: (fn, delay) => timers.push({fn, delay}),
      fetch: async (path, options) => {
        requests.push({path, method: options.method || "GET"});
        if (path === "/api/health") return {ok:true, json:async () => ({ok:true, session_id:serverSession})};
        if (session !== serverSession || forbidden) return {ok:false, status:403};
        return {ok:true, json:async () => ({events:[{id:1, type:"unknown"}]})};
      },
    });
    vm.runInContext(source, context);
    return {context, timers, requests, reloads: () => reloads};
  }
  const old = page("old-session", "new-session");
  vm.runInContext("state.lastEvent = 81", old.context);
  await vm.runInContext("poll()", old.context);
  await old.timers.shift().fn();
  assert.equal(old.reloads(), 1);
  assert.equal(old.timers.length, 0);
  assert.deepEqual(old.requests.map(r => r.path), ["/api/events?after=81", "/api/health"]);
  const fresh = page("new-session", "new-session");
  await vm.runInContext("poll()", fresh.context);
  assert.equal(fresh.requests[0].path, "/api/events?after=0");
  assert.equal(vm.runInContext("state.lastEvent", fresh.context), 1);
  assert.equal(fresh.reloads(), 0);
  assert.ok([...old.requests, ...fresh.requests].every(r => r.method === "GET"));
  const denied = page("same-session", "same-session", true);
  await vm.runInContext("poll()", denied.context);
  for (const delay of [500, 1000, 2000, 4000, 8000, 8000]) {
    const timer = denied.timers.shift();
    assert.equal(timer.delay, delay);
    await timer.fn();
  }
  assert.equal(denied.reloads(), 0);
  assert.equal(denied.requests.filter(r => r.path.startsWith("/api/events")).length, 1);
}
testRestart().catch(error => { console.error(error); process.exitCode = 1; });
