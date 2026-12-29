/* Local orthographic 3D rendering. No external resources or executable scene data. */
(function (root) {
  "use strict";
  const clamp = (n, a, b) => Math.max(a, Math.min(b, n));
  const {viewScale,placeLabels,hitLabel,drawLegendFrame} = root.HelpieViewScale ||
    (typeof require === "function" && require("./scene-view.js"));
  const finite = (n, a, b) => typeof n === "number" && Number.isFinite(n) && n >= a && n <= b;
  const vector = (v, a, b) => Array.isArray(v) && v.length === 3 && v.every(n => finite(n, a, b));
  const keys = (v, list) => v && typeof v === "object" && !Array.isArray(v)
    && Object.keys(v).sort().join(",") === list.slice().sort().join(",");
  function partDistance(position, part) {
    let [x,y,z] = position.map((n,i) => n - part.position[i]);
    const [rx,ry,rz] = part.rotation;
    let c=Math.cos(rz), s=Math.sin(rz);
    [x,y] = [x*c+y*s,-x*s+y*c];
    c=Math.cos(ry); s=Math.sin(ry);
    [x,z] = [x*c-z*s,x*s+z*c];
    c=Math.cos(rx); s=Math.sin(rx);
    [y,z] = [y*c+z*s,-y*s+z*c];
    return Math.hypot(...[x,y,z].map((n,i) => Math.max(0,Math.abs(n)-part.scale[i])));
  }
  function validScene(s) {
    const linked = Array.isArray(s?.primitives) && s.primitives.some(p => p && typeof p === "object" && "id" in p);
    const ids = new Set();
    const counts = {ellipsoid:262, box:8, cone:21, fin:6, cylinder:40, torus:160, pyramid:5};
    return keys(s, ["version", "primitives", "labels", "camera", ...(s && typeof s === "object" && "schematic" in s ? ["schematic"] : [])])
      && (!("schematic" in s) || typeof s.schematic === "boolean") && s.version === 1
      && Array.isArray(s.primitives) && s.primitives.length >= 1 && s.primitives.length <= 64
      && s.primitives.every(p => keys(p, ["kind", "position", "scale", "rotation", "color", ...(linked ? ["id"] : [])])
        && (!linked || (typeof p.id === "string" && /^[a-zA-Z][a-zA-Z0-9_-]{0,31}$/.test(p.id)
          && !ids.has(p.id) && !!ids.add(p.id)))
        && ["ellipsoid", "box", "cone", "fin", "cylinder", "torus", "pyramid"].includes(p.kind)
        && vector(p.position, -10, 10) && vector(p.scale, .01, 10)
        && vector(p.rotation, -Math.PI, Math.PI) && typeof p.color === "string" && /^#[0-9a-f]{6}$/i.test(p.color))
      && s.primitives.reduce((n,p) => n + counts[p.kind], 0) <= 4096
      && Array.isArray(s.labels) && s.labels.length <= 16
      && s.labels.every(l => keys(l, ["text", "position", ...(linked ? ["part"] : [])])
        && (!linked || ids.has(l.part)) && typeof l.text === "string"
        && l.text.length >= 1 && l.text.length <= 256
        && !/[\x00-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]|(?:[a-z][a-z0-9+.-]*:\/\/|(?:javascript|data|file):|www\.)/i.test(l.text)
        && vector(l.position, -10, 10)
        && (!linked || partDistance(l.position,s.primitives.find(p => p.id === l.part)) <= .2))
      && keys(s.camera, ["yaw", "pitch", "zoom"]) && finite(s.camera.yaw, -Math.PI, Math.PI)
      && finite(s.camera.pitch, -1.4, 1.4) && finite(s.camera.zoom, .5, 2);
  }
  function rotate(v, r) {
    let [x, y, z] = v;
    let c = Math.cos(r[0]), s = Math.sin(r[0]);
    [y, z] = [y * c - z * s, y * s + z * c];
    c = Math.cos(r[1]); s = Math.sin(r[1]);
    [x, z] = [x * c + z * s, -x * s + z * c];
    c = Math.cos(r[2]); s = Math.sin(r[2]);
    return [x * c - y * s, x * s + y * c, z];
  }
  function mesh(p) {
    const faces = [];
    const add = points => faces.push(points.map(v => rotate(v.map((n, i) => n * p.scale[i]), p.rotation)
      .map((n, i) => n + p.position[i])));
    if (p.kind === "ellipsoid") {
      const at = (a, b) => [Math.cos(a) * Math.cos(b), Math.sin(a), Math.cos(a) * Math.sin(b)];
      for (let i = 0; i < 12; i++) for (let j = 0; j < 20; j++) {
        const a = -Math.PI / 2 + i * Math.PI / 12, b = j * Math.PI / 10;
        add([at(a, b), at(a, b + Math.PI / 10), at(a + Math.PI / 12, b + Math.PI / 10), at(a + Math.PI / 12, b)]);
      }
    } else if (p.kind === "torus") {
      const at = (a,b) => [( .72+.28*Math.cos(b))*Math.cos(a), .28*Math.sin(b),
        (.72+.28*Math.cos(b))*Math.sin(a)];
      for (let i=0; i<20; i++) for (let j=0; j<8; j++) {
        const a=i*Math.PI/10, b=j*Math.PI/4, da=Math.PI/10, db=Math.PI/4;
        add([at(a,b),at(a+da,b),at(a+da,b+db),at(a,b+db)]);
      }
    } else if (p.kind === "cylinder" || p.kind === "pyramid") {
      const n = p.kind === "pyramid" ? 4 : 20;
      const ring = y => Array.from({length:n}, (_,i) => {
        const a=i*2*Math.PI/n + (n===4 ? Math.PI/4 : 0);
        return [Math.cos(a),y,Math.sin(a)];
      });
      const bottom=ring(-1), top=ring(1);
      add(bottom.slice().reverse());
      if (p.kind === "cylinder") add(top);
      bottom.forEach((v,i) => {
        const j=(i+1)%n;
        add(p.kind === "pyramid" ? [v,bottom[j],[0,1,0]] : [v,bottom[j],top[j],top[i]]);
      });
    } else if (p.kind === "cone") {
      const ring = Array.from({length: 20}, (_, i) => [Math.cos(i * Math.PI / 10), -1, Math.sin(i * Math.PI / 10)]);
      add(ring);
      ring.forEach((v, i) => add([v, ring[(i + 1) % 20], [0, 1, 0]]));
    } else {
      const outline = p.kind === "fin" ? [[-1,-1], [1,-1], [.15,1]] : [[-1,-1], [1,-1], [1,1], [-1,1]];
      const front = outline.map(([x,y]) => [x,y,1]), back = outline.map(([x,y]) => [x,y,-1]);
      add(front); add(back.slice().reverse());
      outline.forEach((_, i) => { const j = (i + 1) % outline.length; add([front[i], back[i], back[j], front[j]]); });
    }
    return faces;
  }
  function prepare(scene) {
    if (!validScene(scene)) return null;
    const faces = scene.primitives.flatMap((p, index) => mesh(p).map(points => ({
      points, color:p.color, part:p.id || `part${index + 1}`
    })));
    const min = [Infinity, Infinity, Infinity], max = [-Infinity, -Infinity, -Infinity];
    for (const face of faces) for (const p of face.points) for (let i = 0; i < 3; i++) {
      min[i] = Math.min(min[i], p[i]); max[i] = Math.max(max[i], p[i]);
    }
    const center = min.map((n, i) => (n + max[i]) / 2);
    let radius = .01;
    for (const face of faces) for (const p of face.points)
      radius = Math.max(radius, Math.hypot(...p.map((n, i) => n - center[i])));
    return {faces, center, radius};
  }
  function project(p, model, camera, w, h) {
    const v = rotate(p.map((n, i) => n - model.center[i]), [camera.pitch, camera.yaw, 0]);
    const scale = Math.min(w * .43, h * .40) / model.radius * camera.zoom;
    return [w / 2 + v[0] * scale, h / 2 - v[1] * scale, v[2] * scale];
  }
  function shade(color, a, b, c) {
    const u = b.map((n, i) => n - a[i]), v = c.map((n, i) => n - a[i]);
    const normal = [u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0]];
    const length = Math.hypot(...normal) || 1;
    // Orient the face toward the viewer regardless of primitive winding.
    const sign = normal[2] < 0 ? -1 : 1;
    const diffuse = Math.max(0, sign * (-.36*normal[0] - .64*normal[1] + .68*normal[2]) / length);
    const rim = (1 - Math.abs(normal[2])/length) ** 3;
    const light = .57 + .46*diffuse;
    const sheen = 32 * diffuse ** 12 + 17 * rim;
    const rgb = [1, 3, 5].map(i => Math.min(255,Math.round(parseInt(color.slice(i, i+2), 16) * light + sheen)));
    return `rgb(${rgb.join(",")})`;
  }
  function projectedFaces(model, camera, w, h) {
    // Compute one camera transform per frame rather than per vertex.
    const cp=Math.cos(camera.pitch), sp=Math.sin(camera.pitch);
    const cy=Math.cos(camera.yaw), sy=Math.sin(camera.yaw);
    const scale=Math.min(w*.43,h*.40)/model.radius*camera.zoom;
    const [cx,cy0,cz]=model.center;
    function transform(p) {
      const x=p[0]-cx, y=p[1]-cy0, z=p[2]-cz;
      const depth=y*sp+z*cp;
      return [w/2+(x*cy+depth*sy)*scale,h/2-(y*cp-z*sp)*scale,(depth*cy-x*sy)*scale];
    }
    return model.faces.map(face => {
      const points = face.points.map(transform);
      return {points, color:face.color, part:face.part, depth:points.reduce((a, p) => a + p[2], 0) / points.length};
    }).sort((a, b) => a.depth - b.depth);
  }
  function labelBoxes(scene, model, camera, w, h, measure) {
    const result = [];
    for (const label of scene.labels) {
      const [x, y] = project(label.position, model, camera, w, h);
      if (x < 0 || x > w || y < 0 || y > h) continue;
      const title = label.text.length > 36 ? label.text.slice(0, 35) + "…" : label.text;
      const width = Math.min(Math.max(1,w-8),measure(title)+16), height = 23;
      result.push({x,y,title,label,preferred:{x:x < w/2 ? x-14-width : x+14,
        y:y-height/2,width,height}});
    }
    const boxes=placeLabels(result.map(r=>r.preferred),w,h);
    return boxes.map((box,i)=>{
      const {x,y,title,label}=result[i];
      return {left:box.x,top:box.y,width:box.width,height:box.height,
        x,y,title,label,number:box.number,hit:box,
        endX:clamp(x,box.x,box.x+box.width),endY:clamp(y,box.y,box.y+box.height)};
    });
  }
  function draw(ctx, scene, model, camera, w, h, clear = true, active = null, selected = null) {
    if (clear) ctx.clearRect(0, 0, w, h);
    const projected = projectedFaces(model, camera, w, h);
    for (const face of projected) {
      const p = face.points;
      ctx.beginPath(); ctx.moveTo(p[0][0], p[0][1]);
      for (const v of p.slice(1)) ctx.lineTo(v[0], v[1]);
      ctx.closePath();
      ctx.fillStyle = shade(selected && face.part === selected ? "#f3a041" : face.color, p[0], p[1], p[2]);
      ctx.fill();
      ctx.strokeStyle = ctx.fillStyle;
      ctx.lineWidth = .65; ctx.stroke();
    }
    ctx.font = '600 12px "Segoe UI", sans-serif'; ctx.textBaseline = "middle";
    const boxes = labelBoxes(scene, model, camera, w, h, s => ctx.measureText(s).width);
    for (const box of boxes) {
      const {left, top, width, height, x, y, title, endX, endY} = box;
      ctx.beginPath(); ctx.moveTo(x,y); ctx.lineTo(endX,endY);
      const highlighted = active?.has(box.label.text) || (selected && box.label.part === selected);
      ctx.strokeStyle = highlighted ? "#a34819" : "#3d6580"; ctx.lineWidth = highlighted ? 2.5 : 1.2; ctx.stroke();
      ctx.beginPath(); ctx.arc(x,y,2.5,0,Math.PI*2); ctx.fillStyle = "#315b76"; ctx.fill();
      ctx.fillStyle = highlighted ? "#ffe6b9" : "#fffdf5"; ctx.fillRect(left,top,width,height);
      ctx.strokeStyle = highlighted ? "#a34819" : "#9aafbb"; ctx.strokeRect(left,top,width,height);
      ctx.fillStyle = highlighted ? "#71300d" : "#26394a";
      if (box.number) { ctx.textAlign="center"; ctx.fillText(String(box.number),left+width/2,top+height/2,width); ctx.textAlign="start"; }
      else ctx.fillText(title,left+8,top+height/2,width-12);
    }
    return boxes;
  }
  const previewModels = new WeakMap();
  function previewModel(scene) {
    if (!scene || typeof scene !== "object") return null;
    if (!previewModels.has(scene)) previewModels.set(scene, prepare(scene));
    return previewModels.get(scene);
  }
  function frames(items, w, h) {
    const all = (Array.isArray(items) ? items : []).slice(0, 3)
      .filter(item => ["scene2d","scene3d"].includes(item?.kind));
    const scenes = (Array.isArray(items) ? items : []).slice(0, 3)
      .map((item, index) => ({item, index})).filter(v => v.item?.kind === "scene3d" && validScene(v.item.scene));
    return scenes.map(v => ({index:v.index, scene:v.item.scene, x:w*.02,
      y:h*(all.indexOf(v.item)+.02)/all.length, width:w*.96, height:h*.96/all.length}));
  }
  function drawFrame(ctx, frame) {
    const model = previewModel(frame.scene);
    if (!model) return;
    ctx.save(); ctx.font='600 12px "Segoe UI", sans-serif';
    const boxes=labelBoxes(frame.scene,model,frame.scene.camera,frame.width,frame.height,s=>ctx.measureText(s).width);
    ctx.restore();
    const entries=boxes.filter(b=>b.number).map(b=>({number:b.number,text:b.label.text}));
    drawLegendFrame(ctx,frame,entries,"#dbe8ea",
      ()=>draw(ctx,frame.scene,model,frame.scene.camera,frame.width,frame.height,false));
  }
  function svgFrame(frame) {
    const model = previewModel(frame.scene);
    if (!model) return "";
    const {width:w, height:h, x, y} = frame;
    const escape = s => String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&apos;"})[c]);
    const boxes=labelBoxes(frame.scene,model,frame.scene.camera,w,h,s => s.length*7);
    const legend=boxes.filter(b=>b.number).map(b=>`${b.number}. ${b.label.text}`);
    const parts = [`<svg x="${x}" y="${y}" width="${w}" height="${h}" viewBox="0 0 ${w} ${h+legend.length*16}" overflow="hidden"><rect width="100%" height="100%" fill="#dbe8ea"/>`];
    for (const face of projectedFaces(model,frame.scene.camera,w,h)) {
      const points = face.points;
      const color = shade(face.color, ...points.slice(0,3));
      parts.push(`<polygon points="${points.map(p => p.slice(0,2).join(",")).join(" ")}" fill="${color}" stroke="${color}" stroke-width=".65"/>`);
    }
    for (const b of boxes) {
      parts.push(`<line x1="${b.x}" y1="${b.y}" x2="${b.endX}" y2="${b.endY}" stroke="#3d6580"/><circle cx="${b.x}" cy="${b.y}" r="2.5" fill="#315b76"/>`);
      parts.push(`<rect x="${b.left}" y="${b.top}" width="${b.width}" height="${b.height}" fill="#fffdf5" stroke="#9aafbb"/><text x="${b.left+8}" y="${b.top+b.height/2}" dominant-baseline="central" font-family="Segoe UI, sans-serif" font-size="12" font-weight="600" fill="#26394a">${escape(b.number || b.title)}</text>`);
    }
    legend.forEach((line,i)=>parts.push(`<text x="8" y="${h+12+i*16}" font-family="Segoe UI, sans-serif" font-size="12" fill="#26394a" textLength="${Math.min(w-16,line.length*7)}" lengthAdjust="spacingAndGlyphs">${escape(line)}</text>`));
    return parts.join("") + "</svg>";
  }
  function mount(doc, scene) {
    const model = prepare(scene);
    if (!model) return null;
    const figure = doc.createElement("figure"); figure.className = "paper-scene";
    if (scene.schematic) {
      const badge = doc.createElement("span"); badge.className = "paper-scene-badge";
      badge.textContent = "Schematic view"; figure.appendChild(badge);
    }
    const canvas = doc.createElement("canvas"); canvas.tabIndex = 0;
    if (!canvas.getContext("2d")) {
      const ns = "http://www.w3.org/2000/svg";
      const svg = doc.createElementNS(ns, "svg");
      svg.setAttribute("viewBox", "0 0 500 320");
      svg.setAttribute("role", "img"); svg.setAttribute("aria-label", "Static 3D illustration");
      const faces = model.faces.map(face => {
        const points = face.points.map(p => project(p, model, scene.camera, 500, 320));
        return {points, color:face.color, depth:points.reduce((a,p) => a+p[2], 0)/points.length};
      }).sort((a,b) => a.depth-b.depth);
      for (const face of faces) {
        const polygon = doc.createElementNS(ns, "polygon");
        polygon.setAttribute("points", face.points.map(p => p.slice(0,2).join(",")).join(" "));
        polygon.setAttribute("fill", shade(face.color, ...face.points.slice(0,3)));
        svg.appendChild(polygon);
      }
      const caption = doc.createElement("figcaption");
      caption.textContent = "Static view. Interactive graphics are unavailable.";
      const labels = doc.createElement("p"); labels.className = "paper-scene-labels";
      labels.textContent = scene.labels.map(l => l.text).join(" · ");
      figure.append(svg, caption, labels);
      figure.setSpeechProgress = progress => {
        labels.textContent = scene.labels.filter((_, i) => !progress || progress.labels.includes(i)).map(l => l.text).join(" · ");
      };
      return figure;
    }
    canvas.setAttribute("aria-label", "Interactive 3D illustration. Use arrow keys to rotate, plus and minus to zoom, and R to reset.");
    const caption = doc.createElement("figcaption");
    caption.textContent = "Drag to rotate · Scroll to zoom · Arrow keys to rotate · R to reset";
    const reset = doc.createElement("button"); reset.type = "button"; reset.textContent = "Reset view";
    caption.appendChild(reset); figure.append(canvas, caption);
    const labels = doc.createElement("p"); labels.className = "paper-scene-labels";
    labels.textContent = scene.labels.map(l => l.text).join(" · ");
    if (scene.labels.length) figure.appendChild(labels);
    const camera = {...scene.camera};
    let viewScene = scene, active = null, selected = null, paintedBoxes = [];
    const tools = doc.createElement("div"); tools.className = "paper-view-tools";
    function tool(name, title, click) {
      const button = doc.createElement("button");
      button.type = "button"; button.textContent = name; button.title = title;
      button.setAttribute("aria-label", title); button.onclick = click;
      tools.appendChild(button);
    }
    for (const [name,yaw,pitch] of [["Front",0,0],["Side",Math.PI/2,0],["Top",0,Math.PI/2]]) {
      tool(name, name+" view", () => { Object.assign(camera,{yaw,pitch}); schedule(); });
    }
    tool("−","Zoom out",()=>zoom(1/1.25));
    tool("+","Zoom in",()=>zoom(1.25));
    figure.appendChild(tools);
    let pointer = null, pending = null, visible = true, disposed = false, observer = null;
    function paint() {
      pending = null;
      if (!visible || disposed) return;
      const rect = canvas.getBoundingClientRect(), w = Math.max(1, rect.width), h = Math.max(1, rect.height);
      const dpr = Math.min(2, root.devicePixelRatio || 1);
      const pw=Math.round(w*dpr), ph=Math.round(h*dpr);
      if (canvas.width !== pw) canvas.width = pw;
      if (canvas.height !== ph) canvas.height = ph;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      ctx.setTransform(dpr,0,0,dpr,0,0);
      paintedBoxes = draw(ctx,viewScene,model,camera,w,h,true,active,selected);
      if (paintedBoxes.some(b=>b.number))
        labels.textContent=paintedBoxes.map(b=>`${b.number}. ${b.label.text}`).join(" · ");
      else labels.textContent=viewScene.labels.map(l=>l.text).join(" · ");
    }
    function schedule() {
      if (!visible || disposed || pending !== null) return;
      if (root.requestAnimationFrame) {
        pending = -1;
        const frame = root.requestAnimationFrame(paint);
        if (pending !== null) pending = frame;
      } else paint();
    }
    function stopFrame() {
      if (pending !== null && root.cancelAnimationFrame) root.cancelAnimationFrame(pending);
      pending = null;
    }
    figure.setSceneVisible = value => {
      if (disposed || visible === !!value) return;
      visible = !!value;
      if (visible) schedule(); else stopFrame();
    };
    figure.disposeScene = () => {
      if (disposed) return;
      disposed = true; stopFrame(); observer?.disconnect(); pointer = null;
    };
    function resetCamera() { selected = null; Object.assign(camera, scene.camera); schedule(); }
    figure.setSpeechProgress = progress => {
      if (!progress) progress={labels:scene.labels.map((_, i)=>i), active:[]};
      const visible = new Set(progress.labels || []);
      viewScene = {...scene, labels:scene.labels.filter((_, i) => visible.has(i))};
      active = new Set((progress.active || []).map(i => scene.labels[i]?.text));
      labels.textContent = viewScene.labels.map(l => l.text).join(" · ");
      schedule();
    };
    function turn(dx, dy) {
      camera.yaw = ((camera.yaw + dx + Math.PI) % (2*Math.PI) + 2*Math.PI) % (2*Math.PI) - Math.PI;
      camera.pitch = clamp(camera.pitch + dy, -Math.PI/2, Math.PI/2); schedule();
    }
    function zoom(factor) { camera.zoom = viewScale(camera.zoom * factor); schedule(); }
    function selectAt(clientX, clientY) {
      const rect = canvas.getBoundingClientRect();
      const x = clientX - (rect.left || 0), y = clientY - (rect.top || 0);
      const label = paintedBoxes.find(b => hitLabel([b.hit],x,y));
      let part = label?.label.part;
      if (!part) {
        const inside = points => {
          let hit = false;
          for (let i=0, j=points.length-1; i<points.length; j=i++) {
            const a=points[i], b=points[j];
            if ((a[1]>y)!==(b[1]>y) && x < (b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0]) hit=!hit;
          }
          return hit;
        };
        part = projectedFaces(model,camera,rect.width,rect.height).reverse().find(f => inside(f.points))?.part;
      }
      selected = selected === part ? null : part || null;
      schedule();
    }
    canvas.addEventListener("pointerdown", e => {
      if (e.button !== 0 || pointer) return;
      pointer = {id:e.pointerId, x:e.clientX, y:e.clientY, startX:e.clientX, startY:e.clientY};
      canvas.setPointerCapture(e.pointerId);
    });
    canvas.addEventListener("pointermove", e => {
      if (!pointer || pointer.id !== e.pointerId) return;
      turn((e.clientX-pointer.x)*.012, (e.clientY-pointer.y)*.012);
      pointer.x = e.clientX; pointer.y = e.clientY;
    });
    for (const event of ["pointerup", "pointercancel", "lostpointercapture"])
      canvas.addEventListener(event, e => {
        if (pointer?.id !== e.pointerId) return;
        if (event === "pointerup" && Math.hypot(e.clientX-pointer.startX,e.clientY-pointer.startY) < 4)
          selectAt(e.clientX,e.clientY);
        pointer = null;
      });
    canvas.addEventListener("wheel", e => { e.preventDefault(); zoom(Math.exp(-clamp(e.deltaY,-100,100)*.002)); }, {passive:false});
    canvas.addEventListener("keydown", e => {
      const actions = {ArrowLeft:() => turn(-.12,0), ArrowRight:() => turn(.12,0),
        ArrowUp:() => turn(0,-.12), ArrowDown:() => turn(0,.12), "+":() => zoom(1.15),
        "=":() => zoom(1.15), "-":() => zoom(1/1.15), r:resetCamera, R:resetCamera};
      if (actions[e.key]) { e.preventDefault(); actions[e.key](); }
    });
    reset.onclick = () => { selected = null; resetCamera(); };
    if (root.ResizeObserver) { observer = new root.ResizeObserver(schedule); observer.observe(canvas); }
    schedule();
    return figure;
  }
  const api = {validScene, rotate, mesh, prepare, project, draw, mount, frames, drawFrame, svgFrame, labelBoxes};
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.HelpieNote3d = api;
})(globalThis);
