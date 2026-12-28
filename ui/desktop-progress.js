(function (root) {
  "use strict";
  function taskStatus(index, total, state) {
    const labels = { running: "Running", pause: "Paused", paused: "Paused",
      stop: "Stopped", stopped: "Stopped", stopping: "Stopping", complete: "Completed" };
    return `${labels[state] || "Idle"} · ${total ? index + 1 : 0}/${total}`;
  }
  function createDesktopProgress({request, render, schedule, cancel, clear}) {
    let current = null, timer = null, generation = 0, stopping = false;
    const active = value => value && ["running", "stopping"].includes(value.state);
    function update(value) {
      if (timer !== null) cancel(timer);
      timer = null;
      current = value;
      generation++;
      render(value);
      if (!active(value)) {
        stopping = false;
        if (value && ["paused", "stopped", "complete"].includes(value.state)) clear();
        return;
      }
      if (!stopping) {
        const version = generation;
        timer = schedule(async () => {
          if (version !== generation || stopping) return;
          try {
            const result = await request("/api/desktop/status", {});
            if (version === generation && !stopping) update(result);
          } catch (_) {
            if (version === generation && !stopping) update(current);
          }
        });
      }
    }
    async function stop(id) {
      if (!active(current) || current.state === "stopping" || !id || current.task_id !== id || stopping) return;
      stopping = true;
      generation++;
      if (timer !== null) cancel(timer);
      timer = null;
      render({...current, state: "stopping"});
      try {
        const result = await request("/api/desktop/stop", {task_id: id});
        if (current?.task_id === id) {
          stopping = false;
          update(result);
        }
      } catch (_) {
        if (current?.task_id === id) {
          stopping = false;
          update(current);
        }
      }
    }
    return {update, stop, get: () => current};
  }
  const exports = {taskStatus, createDesktopProgress};
  if (typeof module !== "undefined" && module.exports) module.exports = exports;
  root.HelpieTaskStatus = exports;
})(globalThis);
