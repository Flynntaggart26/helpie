const assert = require("node:assert/strict");
const diagram = require("../ui/note-2d.js");
const three = require("../ui/note-3d.js");
const svg = require("../ui/note-svg.js");
const scene = {version:1, shapes:[
  {kind:"rect",x:.1,y:.1,width:.2,height:.2,color:"#24465c",fill:"#dce9f0"},
  {kind:"ellipse",x:.5,y:.1,width:.2,height:.2,color:"#24465c",fill:"#dce9f0"},
  {kind:"polygon",points:[[.1,.5],[.3,.5],[.2,.7]],color:"#24465c",fill:"#dce9f0"},
  {kind:"arrow",points:[[.3,.2],[.5,.2]],color:"#3984af"},
  {kind:"line",points:[[.3,.6],[.6,.6]],color:"#3984af"},
  {kind:"curve",points:[[.2,.8],[.5,.7],[.8,.8]],color:"#3984af"},
  {kind:"curve",points:[[.2,.8],[.4,.7],[.6,.7],[.8,.8]],color:"#3984af"}
], labels:[{text:"A & B",x:.1,y:.4,color:"#24465c"}]};
assert.ok(diagram.validDiagram(scene));
for (const mutate of [
  s=>s.shapes[0].kind="script", s=>s.shapes[0].x=NaN,
  s=>s.shapes[0].width=1, s=>s.labels[0].text="file:///private",
  s=>s.labels[0].text="<script>", s=>s.shapes[0].fill="url(example)",
  s=>s.shapes.push(...Array(100).fill(s.shapes[0])), s=>s.extra=true
]) {
  const bad=structuredClone(scene); mutate(bad);
  assert.equal(diagram.validDiagram(bad),false);
  assert.equal(diagram.svg(bad,500,320),"");
}
const rendered=diagram.svg(scene,500,320);
assert.ok(rendered.includes('paint-order="stroke fill"') && rendered.includes('stroke="#fffdf5"'));
for (const token of ["<rect","<ellipse","<polygon","<polyline","<path","A &amp; B"])
  assert.ok(rendered.includes(token),token);
for (const x of [0, .01, .5, .51, .99, 1]) {
  const p=diagram.labelLayout({text:"A long label",x,y:0},600,360);
  assert.ok(p.y>=12 && p.x>=8 && p.x<=592);
  assert.ok(p.align==="left" ? p.x+p.width<=592 : p.x-p.width>=8);
}
assert.ok(diagram.labelLayout({text:"W".repeat(100),x:1,y:1},100,80).compressed);
const edge=structuredClone(scene);
edge.labels[0]={text:"Edge label",x:1,y:0,color:"#24465c"};
assert.ok(diagram.svg(edge,600,360).includes('text-anchor="end"'));
const calls=[];
const ctx=new Proxy({}, {get:(_,k)=>(...args)=>calls.push([k,...args]),set:()=>true});
const items=[{kind:"scene2d",scene}];
const frames=diagram.frames(items,500,320);
diagram.drawFrame(ctx,frames[0]);
for (const method of ["rect","ellipse","quadraticCurveTo","bezierCurveTo","strokeText","fillText"])
  assert.ok(calls.some(c=>c[0]===method),method);
const exported=svg.build(items,[],500,320);
assert.ok(exported.includes("A &amp; B") && exported.includes("<path"));
assert.ok(svg.describe(items,[]).includes("scene2d: A & B"));
const base={version:1,camera:{yaw:0,pitch:0,zoom:1},labels:[],
  primitives:[{kind:"cylinder",position:[0,0,0],scale:[1,1,1],rotation:[0,0,0],color:"#547f98"}]};
for (const kind of ["cylinder","torus","pyramid"]) {
  base.primitives[0].kind=kind;
  assert.ok(three.validScene(base));
  assert.ok(three.prepare(base).faces.length>=5);
}
const mixed=[...items,{kind:"scene3d",scene:base}];
assert.ok(diagram.frames(mixed,500,320)[0].y < three.frames(mixed,500,320)[0].y);
console.log("Dynamic drawing rendering tests passed.");
