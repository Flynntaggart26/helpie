/* Optional next-step controls. Rendering never changes focus or runs an action. */
(function (root) {
  "use strict";
  function suggestion(kind, current) {
    if (!current) return null;
    return kind === "lesson" ? "Review this step" : kind === "saved_note" ? "Open note" : null;
  }

  function createSuggestionView(doc, getState, onAction, onOff) {
    let user = null, reply = null, panel = null, dismissed = false, latestTurn = -1;
    function hide() {
      if (panel) panel.remove();
      panel = null;
    }
    function clear() {
      hide();
      user = reply = null;
      dismissed = false;
    }
    function valid(event) {
      const state = getState();
      return state.enabled === true && !!reply && state.thread === reply.thread
        && event.thread === reply.thread && event.turn === reply.turn
        && event.response_id === reply.response_id;
    }
    function message(event, row) {
      if (event.role === "user") {
        if (event.thread !== getState().thread || !Number.isSafeInteger(event.turn)
            || event.turn <= latestTurn) return;
        clear();
        latestTurn = event.turn;
        if (event.thread) {
          user = {turn:event.turn, thread:event.thread};
        }
      } else if (event.role === "assistant") {
        hide();
        reply = null;
        if (user && row && event.response_id && event.turn === user.turn && event.thread === user.thread) {
          reply = {...user, response_id:event.response_id, row};
        }
      } else clear();
    }
    function show(event) {
      const label = suggestion(event.kind, valid(event));
      if (event.kind === "saved_note" && !/^[0-9a-f]{32}$/.test(event.note_id || "")) return;
      if (label && event.kind === "saved_note" && panel && !dismissed) hide();
      if (!label || panel || dismissed) return;
      panel = doc.createElement("div");
      panel.className = "next-suggestion";
      function button(text, callback) {
        const node = doc.createElement("button");
        node.type = "button";
        node.textContent = text;
        node.addEventListener("mousedown", event => event.preventDefault());
        node.addEventListener("click", callback);
        panel.appendChild(node);
      }
      button(label, () => {
        if (!valid(event)) { hide(); return; }
        dismissed = true;
        hide();
        onAction(event.kind === "saved_note"
          ? {kind:event.kind, response_id:event.response_id, note_id:event.note_id, thread:event.thread}
          : {kind:event.kind, response_id:event.response_id});
      });
      button("Dismiss", () => { dismissed = true; hide(); });
      button("Turn off", () => {
        if (!valid(event)) { hide(); return; }
        dismissed = true;
        hide();
        onOff();
      });
      reply.row.appendChild(panel);
    }
    return {message, show, clear};
  }
  const exports = {suggestion, createSuggestionView};
  if (typeof module !== "undefined" && module.exports) module.exports = exports;
  root.HelpieSuggestion = exports;
})(globalThis);
