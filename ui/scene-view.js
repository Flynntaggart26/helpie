/* Shared bounds for interactive scene zoom. */
(function (root) {
  "use strict";
  function viewScale(value) {
    return typeof value === "number" && Number.isFinite(value)
      ? Math.max(.5, Math.min(3, value)) : 1;
  }
  const api = {viewScale};
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.HelpieViewScale = api;
})(globalThis);
