/* Convert a normalized display point to physical pixels for the overlay. */
(function (root) {
  function markPosition(xy, size, current) {
    if (current !== true || !Array.isArray(xy) || xy.length !== 2
      || !Array.isArray(size) || size.length !== 2
      || !xy.every(n => typeof n === "number" && Number.isFinite(n) && n >= 0 && n <= 1)
      || !size.every(n => typeof n === "number" && Number.isFinite(n) && n > 0)) return null;
    return [xy[0] * size[0], xy[1] * size[1]];
  }
  root.HelpieMarkPosition = markPosition;
  if (typeof module !== "undefined" && module.exports) module.exports = {markPosition};
})(globalThis);
