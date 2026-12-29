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
  // Reserve space beneath the drawing when numbered labels need a legend.
  function drawLegendFrame(ctx, frame, entries, background, paint) {
    const {x,y,width:w,height:h}=frame;
    ctx.save(); ctx.translate(x,y); ctx.beginPath(); ctx.rect(0,0,w,h); ctx.clip();
    ctx.fillStyle=background; ctx.fillRect(0,0,w,h);
    if (!entries.length) { paint(); ctx.restore(); return; }
    ctx.font='12px "Segoe UI", sans-serif';
    const measure=s=>{
      const n=ctx.measureText(s)?.width;
      return Number.isFinite(n) ? n : s.length*7;
    };
    function wrap(text,limit,factor) {
      const lines=[];
      let line="";
      for (let word of text.split(/\s+/)) {
        if (line && measure(line+" "+word)*factor>limit) { lines.push(line); line=""; }
        while (word.length>1 && measure(word)*factor>limit) {
          let n=word.length-1;
          while (n>1 && measure(word.slice(0,n))*factor>limit) n--;
          lines.push(word.slice(0,n)); word=word.slice(n);
        }
        line+=(line?" ":"")+word;
      }
      if (line) lines.push(line);
      return lines;
    }
    let best, factor=1;
    for (let trial=20;trial>=12;trial--) {
      factor=trial/20;
      best=null;
      for (let count=1;count<=Math.min(4,entries.length);count++) {
        const cw=Math.max(1,(w-16-(count-1)*8)/count);
        const columns=Array.from({length:count},()=>[]);
        entries.forEach((entry,i)=>{
          const col=columns[Math.floor(i*count/entries.length)];
          col.push(...wrap(`${entry.number}. ${entry.text}`,cw,factor));
        });
        const rows=Math.max(...columns.map(c=>c.length));
        if (!best || rows<best.rows) best={columns,cw,rows};
      }
      if (best.rows*15*factor+8<=h*.55) break;
    }
    factor=Math.min(factor,Math.max(.05,(h*.55-8)/(best.rows*15)));
    const legendHeight=best.rows*15*factor+8;
    const available=Math.max(1,h-legendHeight);
    const scale=Math.min(1,available/h);
    ctx.save(); ctx.translate((w-w*scale)/2,0); ctx.scale(scale,scale); paint(); ctx.restore();
    ctx.fillStyle="#26394a"; ctx.font=`${12*factor}px "Segoe UI", sans-serif`;
    ctx.textAlign="left"; ctx.textBaseline="top";
    best.columns.forEach((lines,col)=>lines.forEach((line,row)=>
      ctx.fillText(line,8+col*(best.cw+8),available+4+row*15*factor,best.cw)));
    ctx.restore();
  }
  const api = {viewScale, placeLabels, hitLabel, drawLegendFrame};
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.HelpieViewScale = api;
})(globalThis);
