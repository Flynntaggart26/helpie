/* Shared bounds for interactive scene zoom. */
(function (root) {
  "use strict";
  function viewScale(value) {
    return typeof value === "number" && Number.isFinite(value)
      ? Math.max(.5, Math.min(3, value)) : 1;
  }
  // All coordinates are CSS pixels, including at browser/device zoom.
  function placeLabels(boxes, width, height) {
    if (!Array.isArray(boxes) || !Number.isFinite(width) || !Number.isFinite(height)
        || width <= 0 || height <= 0) return [];
    const clamp = (v,a,b) => Math.max(a, Math.min(b,v));
    const overlaps = (a,b) => a.x < b.x+b.width+2 && a.x+a.width+2 > b.x
      && a.y < b.y+b.height+2 && a.y+a.height+2 > b.y;
    function place(numbered, numberSize = 18) {
      const placed = [];
      for (const box of boxes) {
        const w = numbered ? Math.min(numberSize,width) : box.width;
        const h = numbered ? Math.min(numberSize,height) : box.height;
        if (![box.x,box.y,w,h].every(Number.isFinite) || w <= 0 || h <= 0 || w > width || h > height) return null;
        const pad = width-w >= 4 && height-h >= 4 ? 2 : 0;
        const x = clamp(box.x,pad,width-w-pad), y = clamp(box.y,pad,height-h-pad);
        const candidates = [[x,y]];
        for (let r=1;r<=12;r++) for (const [dx,dy] of [[0,-1],[0,1],[-1,0],[1,0],[-1,-1],[1,-1],[-1,1],[1,1]])
          candidates.push([clamp(x+dx*r*(w+2),pad,width-w-pad),clamp(y+dy*r*(h+2),pad,height-h-pad)]);
        for (let yy=pad;yy<=height-h-pad;yy+=h+2) for (let xx=pad;xx<=width-w-pad;xx+=w+2)
          candidates.push([xx,yy]);
        const candidate = candidates.map(([x,y])=>({x,y,width:w,height:h}))
          .find(b=>!placed.some(p=>overlaps(b,p)));
        if (!candidate) return null;
        if (numbered) candidate.number = placed.length+1;
        placed.push(candidate);
      }
      return placed;
    }
    const full = place(false);
    if (full) return full;
    for (let size=18;size>=8;size--) {
      const numbered=place(true,size);
      if (numbered) return numbered;
    }
    return [];
  }
  function hitLabel(boxes,x,y) {
    return boxes.find(b=>x>=b.x && x<b.x+b.width && y>=b.y && y<b.y+b.height);
  }
  const api = {viewScale, placeLabels, hitLabel};
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.HelpieViewScale = api;
})(globalThis);
