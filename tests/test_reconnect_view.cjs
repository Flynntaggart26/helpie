const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

async function testReconnect() {
  const timers = [], requests = [];
  let eventFailures = 2, healthFailures = 6;
  const document = {querySelector: () => ({content: "synthetic-token"})};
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
