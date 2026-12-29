/* Local rendering for bounded educational diagrams. */
(function (root) {
  "use strict";
  const keys = (v, list) => v && typeof v === "object" && !Array.isArray(v)
    && Object.keys(v).sort().join(",") === list.slice().sort().join(",");
  const num = (v, a = 0, b = 1) => typeof v === "number" && Number.isFinite(v) && v >= a && v <= b;
  const color = c => typeof c === "string" && /^#[0-9a-f]{6}$/i.test(c);
  const point = p => Array.isArray(p) && p.length === 2 && p.every(v => num(v));
  const plot = root.HelpieGeometryPlot || (typeof require === "function" ? require("./geometry-plot.js") : null);
  const placeLabels = (...args) => (root.HelpieViewScale ||
    (typeof require === "function" && require("./scene-view.js"))).placeLabels(...args);
  const step = v => Number.isInteger(v) && v >= 0 && v <= 31;
  const fields = (v, required, optional = []) => keys(v, [...required, ...optional.filter(k => Object.hasOwn(v,k))]);
  function validDiagram(s) {
    if (!keys(s, ["version", "shapes", "labels"]) || s.version !== 1 ||
      !Array.isArray(s.shapes) || !s.shapes.length || s.shapes.length > 96 ||
      !Array.isArray(s.labels) || s.labels.length > 64) return false;
    return s.shapes.every(p => {
      if (!p || !color(p.color) || (Object.hasOwn(p,"step") && !step(p.step))
          || (Object.hasOwn(p,"dashed") && (p.kind !== "line" || typeof p.dashed !== "boolean"))) return false;
      if (["rect", "ellipse"].includes(p.kind)) return fields(p, ["kind","x","y","width","height","color","fill"], ["step"])
        && num(p.x) && num(p.y) && num(p.width,.001) && num(p.height,.001)
        && p.x+p.width <= 1 && p.y+p.height <= 1 && color(p.fill);
      if (!["line","arrow","curve","polygon"].includes(p.kind) ||
          !fields(p, ["kind","points","color", ...(p.kind === "polygon" ? ["fill"] : [])], ["step", ...(p.kind === "line" ? ["dashed"] : [])]) ||
          !Array.isArray(p.points) || !p.points.every(point)) return false;
      return p.kind === "polygon" ? p.points.length >= 3 && p.points.length <= 12 && color(p.fill)
        : p.kind === "curve" ? [3,4].includes(p.points.length) : p.points.length === 2;
    }) && s.labels.every(l => l && fields(l, ["text","x","y","color"], ["step"]) && (!Object.hasOwn(l,"step") || step(l.step)) && typeof l.text === "string"
      && l.text.trim().length > 0 && l.text.length <= 100 && num(l.x) && num(l.y) && color(l.color)
      && !/[\x00-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]|(?:[a-z][a-z0-9+.-]*:\/\/|(?:javascript|data|file):|www\.)|[a-z]:[\\/]|(?:^|\s)(?:\/|\\)|[<>]/i.test(l.text));
  }
  const esc = s => String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&apos;"})[c]);
  const font = '600 16px "Segoe UI", sans-serif';
  let measureContext;
  function measureLabel(text, ctx) {
    if (!ctx && typeof document !== "undefined") {
      if (!measureContext) measureContext = document.createElement("canvas").getContext("2d");
      ctx = measureContext;
    }
    if (ctx && typeof ctx.measureText === "function") {
      ctx.font=font;
      const width=ctx.measureText(text)?.width;
      if (Number.isFinite(width)) return width;
    }
    return Array.from(text).reduce((sum,c)=>sum + (/[MW@]/.test(c)?16:/[ilI., ]/.test(c)?5:9),0);
  }
  function labelLayout(l,w,h,ctx) {
    const margin=Math.min(8,w/4), maxWidth=Math.max(1,w-2*margin);
    const measured=measureLabel(l.text,ctx), width=Math.min(maxWidth,measured);
    const end=l.x>.5;
    const x=end ? Math.max(margin+width,Math.min(w-margin,l.x*w))
      : Math.max(margin,Math.min(w-margin-width,l.x*w));
    return {x,y:Math.max(Math.min(12,h/2),Math.min(h-Math.min(12,h/2),l.y*h)),
      align:end?"right":"left",width,compressed:measured>maxWidth};
  }
  function arrowHead(points) {
    const [a,b] = points, angle = Math.atan2(b[1]-a[1],b[0]-a[0]);
    return [b, [b[0]-10*Math.cos(angle-.48),b[1]-10*Math.sin(angle-.48)],
      [b[0]-10*Math.cos(angle+.48),b[1]-10*Math.sin(angle+.48)]];
  }
  function visible(element, state) {
    return !state || state.done || state.step_count == null || (element.step || 0) < state.step_count;
  }
  function geometry(scene) {
    return scene.shapes.some(p => p.kind === "polygon");
  }
  function coordinates(scene,w,h) {
    const side=geometry(scene) ? Math.min(w,h) : null;
    const width=side || w, height=side || h, x=(w-width)/2, y=(h-height)/2;
    return {width,height,x,y,point:([a,b])=>[x+a*width,y+b*height]};
  }
  function fancyLabels(scene,w,h,state,coord) {
    const labels=scene.labels.filter(l=>visible(l,state));
    const mapped=labels.map(l=>({...l,x:(coord.x+l.x*coord.width)/w,y:(coord.y+l.y*coord.height)/h}));
    const boxes=placeLabels(mapped.map(l=>{
      const size=plot.labelSize(l.text);
      return {x:l.x*w-size.w/2,y:l.y*h-size.h/2,width:size.w,height:size.h};
    }),w,h);
    return boxes.map((b,i)=>({label:mapped[i],box:{x:b.x,y:b.y,w:b.width,h:b.height},number:b.number}));
  }
  function mathSvg(text, box, color, number, end = false) {
    const n=plot.notation(number ? String(number) : text);
    const x=box.x+box.w/2, y=box.y+box.h/2;
    const base=`fill="${color}" stroke="#fffdf5" stroke-width="3" paint-order="stroke fill" font-family="Segoe UI, sans-serif" font-size="16" font-weight="600" text-anchor="middle" dominant-baseline="central"`;
    if (n.kind==="fraction") return `<g><text x="${x}" y="${y-9}" ${base}>${esc(n.numerator)}</text><line x1="${box.x+2}" y1="${y}" x2="${box.x+box.w-2}" y2="${y}" stroke="${color}"/><text x="${x}" y="${y+9}" ${base}>${esc(n.denominator)}</text></g>`;
    if (n.kind==="power") {
      const left=box.x+2, shift=n.base.length*9;
      return `<g><text x="${left+shift/2}" y="${y+2}" ${base}>${esc(n.base)}</text><text x="${left+shift+3}" y="${y-5}" ${base}>${esc(n.exponent)}</text></g>`;
    }
    if (end && !number) return `<text x="${box.x+box.w}" y="${y}" ${base.replace('text-anchor="middle"','text-anchor="end"')}>${esc(n.text)}</text>`;
    return `<text x="${x}" y="${y}" ${base}>${esc(n.text)}</text>`;
  }
  function mathDraw(ctx, text, box, color, number) {
    const n=plot.notation(number ? String(number) : text);
    const x=box.x+box.w/2,y=box.y+box.h/2;
    ctx.font=font; ctx.textAlign="center"; ctx.textBaseline="middle"; ctx.fillStyle=color; ctx.strokeStyle=color;
    if (n.kind==="fraction") {
      ctx.fillText(n.numerator,x,y-9); ctx.beginPath(); ctx.moveTo(box.x+2,y);
      ctx.lineTo(box.x+box.w-2,y); ctx.stroke(); ctx.fillText(n.denominator,x,y+9);
    } else if(n.kind==="power") {
      const left=box.x+2, shift=n.base.length*9;
      ctx.fillText(n.base,left+shift/2,y+2); ctx.font='600 12px "Segoe UI", sans-serif';
      ctx.fillText(n.exponent,left+shift+3,y-5);
    } else {
      ctx.strokeStyle="#fffdf5"; ctx.lineWidth=4; ctx.strokeText?.(n.text,x,y);
      ctx.fillText(n.text,x,y);
    }
  }
  function draw(ctx, scene, w, h, state = null, showLegend = true) {
    if (!validDiagram(scene)) return;
    const coord=coordinates(scene,w,h);
    for (const p of scene.shapes) {
      if (!visible(p,state)) continue;
      ctx.beginPath(); ctx.strokeStyle = p.color; ctx.lineWidth = 2;
      ctx.setLineDash?.(p.dashed ? [5,4] : []);
      if (p.kind === "rect" || p.kind === "ellipse") {
        const [x,y]=coord.point([p.x,p.y]),a=p.width*coord.width,b=p.height*coord.height;
        if (p.kind === "rect") ctx.rect(x,y,a,b);
        else ctx.ellipse(x+a/2,y+b/2,a/2,b/2,0,0,Math.PI*2);
        ctx.fillStyle=p.fill; ctx.fill(); ctx.stroke(); continue;
      }
      const pts=p.points.map(coord.point); ctx.moveTo(...pts[0]);
      if (p.kind === "curve") {
        if (pts.length === 3) ctx.quadraticCurveTo(...pts[1],...pts[2]);
        else ctx.bezierCurveTo(...pts[1],...pts[2],...pts[3]);
      } else for (const pt of pts.slice(1)) ctx.lineTo(...pt);
      if (p.kind === "polygon") { ctx.closePath(); ctx.fillStyle=p.fill; ctx.fill(); }
      ctx.stroke();
      if (p.kind === "arrow") {
        const head=arrowHead(pts); ctx.beginPath(); ctx.moveTo(...head[0]);
        ctx.lineTo(...head[1]); ctx.lineTo(...head[2]); ctx.closePath(); ctx.fillStyle=p.color; ctx.fill();
      }
    }
    ctx.setLineDash?.([]);
    const layout=fancyLabels(scene,w,h,state,coord);
    if (layout) {
      for (const l of layout) mathDraw(ctx,l.label.text,l.box,l.label.color,l.number);
      if (showLegend && layout.some(l=>l.number)) {
        ctx.font='12px "Segoe UI", sans-serif'; ctx.textAlign="left";
        layout.forEach((l,i)=>ctx.fillText(`${l.number}. ${l.label.text}`,8,14+i*16,w-16));
      }
      return;
    }
    ctx.font=font; ctx.textBaseline="middle";
    for (const l of scene.labels) {
      if (!visible(l,state)) continue;
      const p=labelLayout(l,w,h,ctx); ctx.textAlign=p.align;
      ctx.strokeStyle="#fffdf5"; ctx.lineWidth=4; ctx.lineJoin="round";
      ctx.strokeText(l.text,p.x,p.y,p.width); ctx.fillStyle=l.color;
      ctx.fillText(l.text,p.x,p.y,p.width);
    }
  }
  function svg(scene,w,h,state = null) {
    if (!validDiagram(scene) || !num(w,1,10000) || !num(h,1,10000)) return "";
    const out=[`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="Educational diagram"><rect width="100%" height="100%" fill="#fffdf5"/>`];
    const coord=coordinates(scene,w,h);
    for (const p of scene.shapes) {
      if (!visible(p,state)) continue;
      const animate=p.dashed && state && state.animate_step === (p.step || 0);
      const style=`stroke="${p.color}" stroke-width="2" ${p.dashed?'stroke-dasharray="5 4" ':''}${animate?'class="diagram-guide-in" ':''}`;
      if (p.kind === "rect" || p.kind === "ellipse") {
        const [x,y]=coord.point([p.x,p.y]),a=p.width*coord.width,b=p.height*coord.height;
        out.push(p.kind === "rect" ? `<rect x="${x}" y="${y}" width="${a}" height="${b}" ${style}fill="${p.fill}"/>`
          : `<ellipse cx="${x+a/2}" cy="${y+b/2}" rx="${a/2}" ry="${b/2}" ${style}fill="${p.fill}"/>`);
      } else {
        const pts=p.points.map(coord.point);
        const coords=pts.map(p=>p.join(",")).join(" ");
        if (p.kind === "curve") {
          const d=`M ${pts[0].join(" ")} ${pts.length===3?"Q":"C"} ${pts.slice(1).map(p=>p.join(" ")).join(" ")}`;
          out.push(`<path d="${d}" ${style}fill="none"/>`);
        } else if (p.kind === "polygon") out.push(`<polygon points="${coords}" ${style}fill="${p.fill}"/>`);
        else {
          out.push(`<polyline points="${coords}" ${style}fill="none"/>`);
          if (p.kind === "arrow") out.push(`<polygon points="${arrowHead(pts).map(p=>p.join(",")).join(" ")}" fill="${p.color}"/>`);
        }
      }
    }
    const layout=fancyLabels(scene,w,h,state,coord);
    if (layout) {
      for (const l of layout) {
        const label=mathSvg(l.label.text,l.box,l.label.color,l.number,l.label.x>.5);
        out.push(state && l.label.color === "#a34819" ? `<g class="diagram-label-active">${label}</g>` : label);
      }
      if (layout.some(l=>l.number)) {
        const lines=plot.legendLines(layout,w), extra=lines.length*16+12;
        out[0]=out[0].replace(`viewBox="0 0 ${w} ${h}"`,`viewBox="0 0 ${w} ${h+extra}"`);
        lines.forEach((line,i)=>out.push(`<text x="8" y="${h+14+i*16}" font-family="Segoe UI, sans-serif" font-size="12" fill="#24465c">${esc(line)}</text>`));
      }
      return out.join("")+"</svg>";
    }
    for (const l of scene.labels) {
      if (!visible(l,state)) continue;
      const p=labelLayout(l,w,h);
      out.push(`<text x="${p.x}" y="${p.y}" text-anchor="${p.align==="right"?"end":"start"}" ${p.compressed?`textLength="${p.width}" lengthAdjust="spacingAndGlyphs" `:""}dominant-baseline="central" font-family="Segoe UI, sans-serif" font-size="16" font-weight="600" fill="${l.color}" stroke="#fffdf5" stroke-width="4" stroke-linejoin="round" paint-order="stroke fill">${esc(l.text)}</text>`);
    }
    return out.join("")+"</svg>";
  }
  function frames(items,w,h) {
    const scenes=(Array.isArray(items)?items:[]).slice(0,3).map((item,index)=>({item,index}))
      .filter(v=>v.item?.kind==="scene2d" && validDiagram(v.item.scene));
    const all=(Array.isArray(items)?items:[]).slice(0,3).filter(v=>["scene2d","scene3d"].includes(v?.kind));
    return scenes.map(v=>({index:v.index,scene:v.item.scene,x:w*.02,
      y:h*(all.indexOf(v.item)+.02)/all.length,width:w*.96,height:h*.96/all.length}));
  }
  function drawFrame(ctx,f) {
    if (!validDiagram(f.scene)) return;
    const layout=fancyLabels(f.scene,f.width,f.height,null,coordinates(f.scene,f.width,f.height));
    const entries=layout.filter(l=>l.number).map(l=>({number:l.number,text:l.label.text}));
    const {drawLegendFrame}=root.HelpieViewScale ||
      (typeof require === "function" && require("./scene-view.js"));
    drawLegendFrame(ctx,f,entries,"#fffdf5",()=>draw(ctx,f.scene,f.width,f.height,null,false));
  }
  function svgFrame(f) {
    const inner=svg(f.scene,f.width,f.height);
    return inner ? inner.replace("<svg ",`<svg x="${f.x}" y="${f.y}" width="${f.width}" height="${f.height}" `) : "";
  }
  function mount(doc,scene) {
    const source=svg(scene,320,240);
    if (!source || typeof DOMParser === "undefined") return null;
    const parsed=new DOMParser().parseFromString(source,"image/svg+xml");
    if (parsed.documentElement.localName !== "svg" || parsed.querySelector("parsererror")) return null;
    const figure=doc.createElement("figure"); figure.className="paper-figure paper-diagram";
    const scroll=doc.createElement("div"); scroll.className="paper-diagram-scroll";
    scroll.tabIndex=0; scroll.setAttribute("role","region");
    scroll.setAttribute("aria-label","Educational diagram. Scroll to view the full drawing.");
    scroll.appendChild(doc.importNode(parsed.documentElement,true)); figure.appendChild(scroll);
    let caption;
    if (scene.labels.length) {
      caption=doc.createElement("figcaption");
      caption.textContent=scene.labels.map(l=>l.text).join(" · "); figure.appendChild(caption);
    }
    let progress=null, width=320, height=240, animateStep, zoom=1, observer, drag;
    const tools=doc.createElement("div");
    tools.className="paper-view-tools";
    function control(text, title, click) {
      const button=doc.createElement("button");
      button.type="button"; button.textContent=text; button.title=title;
      button.setAttribute("aria-label",title); button.onclick=click;
      tools.appendChild(button); return button;
    }
    const smaller=control("−","Zoom out",()=>resize(zoom-.25));
    const fit=control("100%","Fit diagram",()=>resize(1));
    const bigger=control("+","Zoom in",()=>resize(zoom+.25));
    figure.appendChild(tools);
    function applyZoom() {
      const drawing=scroll.firstElementChild;
      if (!drawing?.style) return;
      drawing.style.width=zoom*100+"%";
      drawing.style.maxWidth="none";
      scroll.style.maxHeight=zoom===1 ? "" : height+"px";
      scroll.classList.toggle("is-zoomed",zoom>1);
      smaller.disabled=zoom===1; bigger.disabled=zoom===3;
      fit.textContent=Math.round(zoom*100)+"%";
    }
    function resize(value) {
      const cx=(scroll.scrollLeft+scroll.clientWidth/2)/zoom;
      const cy=(scroll.scrollTop+scroll.clientHeight/2)/zoom;
      zoom=Math.min(3,Math.max(1,value)); applyZoom();
      scroll.scrollLeft=zoom===1?0:cx*zoom-scroll.clientWidth/2;
      scroll.scrollTop=zoom===1?0:cy*zoom-scroll.clientHeight/2;
    }
    applyZoom();
    scroll.addEventListener("keydown",e=>{
      if (e.ctrlKey || e.altKey || e.metaKey) return;
      if (!["+","=","-","0"].includes(e.key)) return;
      e.preventDefault(); resize(e.key==="0"?1:zoom+(e.key==="-"?-.25:.25));
    });
    scroll.addEventListener("pointerdown",e=>{
      if(zoom===1 || e.button!==0 || drag) return;
      drag={id:e.pointerId,x:scroll.scrollLeft+e.clientX,y:scroll.scrollTop+e.clientY};
      scroll.setPointerCapture(e.pointerId);
    });
    scroll.addEventListener("pointermove",e=>{
      if(drag?.id!==e.pointerId) return;
      scroll.scrollLeft=drag.x-e.clientX; scroll.scrollTop=drag.y-e.clientY;
    });
    scroll.addEventListener("lostpointercapture",()=>{drag=null;});
    figure.disposeScene=()=>{observer?.disconnect(); drag=null;};
    const stepped=[...scene.shapes,...scene.labels].some(e=>(e.step || 0)>0);
    const update = () => {
      const active = new Set(progress?.active || []);
      const spoken = Array.isArray(progress?.labels) ? new Set(progress.labels) : null;
      const labels = scene.labels.flatMap((label,index) => visible(label,progress)
        && (stepped || !spoken || spoken.has(index))
        ? [{...label,color:active.has(index) ? "#a34819" : label.color}] : []);
      const drawing=svg({...scene,labels},width,height,progress ? {...progress,animate_step:animateStep} : null);
      const next=new DOMParser().parseFromString(drawing,"image/svg+xml");
      if (next.documentElement.localName === "svg" && !next.querySelector("parsererror"))
        scroll.replaceChildren(doc.importNode(next.documentElement,true));
      applyZoom();
      if (caption) caption.textContent=labels.map(l=>l.text).join(" · ");
    };
    figure.setSpeechProgress = state => {
      animateStep=Number.isInteger(state?.step_count) && state.step_count > (progress?.step_count ?? 0)
        ? state.step_count-1 : undefined;
      progress=state; update(); animateStep=undefined;
    };
    if (typeof ResizeObserver !== "undefined") {
      let connected=false;
      observer=new ResizeObserver(entries => {
        if (!figure.isConnected && connected) { observer.disconnect(); return; }
        connected=connected || figure.isConnected;
        const next=Math.max(240,Math.min(900,Math.floor(entries[0].contentRect.width)));
        if (next !== width) { width=next; height=Math.max(240,Math.round(width*.6)); update(); }
      });
      observer.observe(scroll);
    }
    return figure;
  }
  const api={validDiagram,draw,svg,frames,drawFrame,svgFrame,mount,labelLayout};
  if (typeof module !== "undefined" && module.exports) module.exports=api;
  else root.HelpieNote2d=api;
})(globalThis);
