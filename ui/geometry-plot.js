/* Plot segmentation and readable labels for paper diagrams. */
(function(root) {
  "use strict";
  function splitPlot(points, bounds = null) {
    const result=[]; let segment=[];
    const flush=()=>{ if(segment.length) result.push(segment); segment=[]; };
    for (const p of Array.isArray(points) ? points : []) {
      const valid=Array.isArray(p) && p.length===2 && p.every(Number.isFinite)
        && (!bounds || (p[0]>=bounds[0] && p[1]>=bounds[1] && p[0]<=bounds[2] && p[1]<=bounds[3]));
      if (!valid) flush();
      else segment.push([p[0],p[1]]);
    }
    flush(); return result;
  }
  function notation(text) {
    const fraction=String(text).match(/^([−-]?)(\d+)\/(\d+)$/);
    if (fraction) return {kind:"fraction", numerator:fraction[1]+fraction[2], denominator:fraction[3]};
    const power=String(text).match(/^(.+?)([⁰¹²³⁴⁵⁶⁷⁸⁹]+)$/);
    if (power) return {kind:"power", base:power[1], exponent:Array.from(power[2],c=>"⁰¹²³⁴⁵⁶⁷⁸⁹".indexOf(c)).join("")};
    return {kind:"text", text:String(text)};
  }
  function labelSize(text) {
    const n=notation(text);
    if(n.kind==="fraction") return {w:Math.max(n.numerator.length,n.denominator.length)*9+8,h:34};
    if(n.kind==="power") return {w:n.base.length*9+n.exponent.length*7+4,h:23};
    return {w:Math.max(12,Array.from(n.text).reduce((s,c)=>s+(/[MW@]/.test(c)?15:/[ilI., ]/.test(c)?5:9),0))+4,h:20};
  }
  const overlaps=(a,b)=>a.x<b.x+b.w+2 && a.x+a.w+2>b.x && a.y<b.y+b.h+2 && a.y+a.h+2>b.y;
  function layoutLabels(labels,w,h) {
    function place(numbered) {
      const placed=[];
      for (let i=0;i<labels.length;i++) {
        const l=labels[i], size=numbered ? {w:18,h:18} : labelSize(l.text);
        if(size.w>w-4 || size.h>h-4) return null;
        const clamp=(v,a,b)=>Math.max(a,Math.min(b,v));
        const x=clamp(l.x*w-size.w/2,2,w-size.w-2), y=clamp(l.y*h-size.h/2,2,h-size.h-2);
        const candidates=[[x,y]];
        for(let r=1;r<=12;r++) for(const [dx,dy] of [[0,-1],[0,1],[-1,0],[1,0],[-1,-1],[1,-1],[-1,1],[1,1]])
          candidates.push([clamp(x+dx*r*(size.w+4),2,w-size.w-2),clamp(y+dy*r*(size.h+4),2,h-size.h-2)]);
        if(numbered) for(let yy=2;yy<=h-size.h-2;yy+=size.h+4)
          for(let xx=2;xx<=w-size.w-2;xx+=size.w+4) candidates.push([xx,yy]);
        const box=candidates.map(([x,y])=>({x,y,...size})).find(b=>!placed.some(p=>overlaps(b,p.box)));
        if(!box) return null;
        placed.push({label:l,box,...(numbered?{number:i+1}:{})});
      }
      return placed;
    }
    return place(false) || place(true) || [];
  }
  function legendLines(layout,w) {
    const max=Math.max(8,Math.floor((w-16)/8)), lines=[];
    for (const entry of layout) {
      const text=`${entry.number}. ${entry.label.text}`;
      let line="";
      for (let word of text.split(/\s+/)) {
        if (line && line.length+word.length+1>max) { lines.push(line); line=""; }
        while (word.length>max) { lines.push(word.slice(0,max)); word=word.slice(max); }
        line+=(line?" ":"")+word;
      }
      if (line) lines.push(line);
    }
    return lines;
  }
  const api={splitPlot,notation,labelSize,layoutLabels,legendLines};
  if(typeof module!=="undefined" && module.exports) module.exports=api;
  else root.HelpieGeometryPlot=api;
})(globalThis);
