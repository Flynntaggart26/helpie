const assert = require("node:assert/strict");
const {placeLabels,hitLabel} = require("../ui/scene-view.js");
const three = require("../ui/note-3d.js");

function test_visual_labels() {
  const edge = placeLabels([{x:310,y:0,width:50,height:20}],320,180)[0];
  assert.ok(edge.x <= 270);
  assert.ok(edge.y >= 0 && edge.y + edge.height <= 180);
  const boxes = placeLabels(Array.from({length:8},()=>({x:310,y:0,width:50,height:20})),320,180);
  for (const [i,a] of boxes.entries()) {
    assert.ok(a.x >= 0 && a.y >= 0 && a.x+a.width <= 320 && a.y+a.height <= 180);
    for (const b of boxes.slice(i+1)) assert.ok(a.x+a.width <= b.x || b.x+b.width <= a.x || a.y+a.height <= b.y || b.y+b.height <= a.y);
  }
  const crowded=placeLabels(Array.from({length:12},()=>({x:0,y:0,width:100,height:30})),100,70);
  assert.equal(crowded.length,12);
  assert.ok(crowded.every((b,i)=>b.number===i+1));
  // CSS pixels remain the units at 300% device zoom.
  const scaled=placeLabels([{x:310,y:0,width:50,height:20}],320,180);
  assert.equal(hitLabel(scaled,scaled[0].x+1,scaled[0].y+1),scaled[0]);
  assert.equal(hitLabel(scaled,310,179),undefined);
  assert.equal(typeof three.labelBoxes,"function");
  const scene={version:1,camera:{yaw:0,pitch:0,zoom:1},
    primitives:[{id:"body",kind:"box",position:[0,0,0],scale:[1,1,1],rotation:[0,0,0],color:"#547f98"}],
    labels:[{part:"body",text:"Body",position:[1,0,0]}]};
  const model=three.prepare(scene);
  const labels=three.labelBoxes(scene,model,scene.camera,320,180,s=>s.length*7);
  assert.equal(labels.length,1);
  assert.equal(hitLabel(labels.map(b=>b.hit),labels[0].left+1,labels[0].top+1),labels[0].hit);
  // Match the script order used by the desktop page.
  const vm=require("node:vm"), fs=require("node:fs"), context=vm.createContext({});
  for (const file of ["geometry-plot.js","note-2d.js","scene-view.js","note-3d.js"])
    vm.runInContext(fs.readFileSync(require.resolve("../ui/"+file),"utf8"),context);
  const diagram={version:1,shapes:[{kind:"line",points:[[0,0],[1,1]],color:"#24465c"}],
    labels:[{text:"Edge",x:1,y:0,color:"#24465c"}]};
  assert.ok(context.HelpieNote2d.svg(diagram,320,180).includes("Edge"));
  const frames=new Map();
  let id=0;
  global.requestAnimationFrame=fn=>{frames.set(++id,fn);return id;};
  global.cancelAnimationFrame=id=>frames.delete(id);
  class Element {
    append() {} appendChild() {} setAttribute() {} addEventListener() {}
    getContext() { return {}; }
  }
  try {
    const figure=three.mount({createElement:()=>new Element()},scene);
    assert.equal(frames.size,1);
    figure.setSceneVisible(false);
    figure.setSpeechProgress(null);
    assert.equal(frames.size,0);
    figure.setSceneVisible(true);
    assert.equal(frames.size,1);
    figure.disposeScene();
    assert.equal(frames.size,0);
  } finally {
    delete global.requestAnimationFrame;
    delete global.cancelAnimationFrame;
  }
}
test_visual_labels();

function test_export_legends() {
  const two=require("../ui/note-2d.js");
  const scene2={version:1,shapes:[{kind:"line",points:[[0,0],[1,1]],color:"#24465c"}],
    labels:[{text:"Long diagram label ".repeat(4).trim(),x:.5,y:.5,color:"#24465c"}]};
  const scene3={version:1,camera:{yaw:0,pitch:0,zoom:1},
    primitives:[{id:"body",kind:"box",position:[0,0,0],scale:[1,1,1],rotation:[0,0,0],color:"#547f98"}],
    labels:Array.from({length:16},(_,i)=>({part:"body",text:"Long body label with a lengthy description "+i,position:[0,0,0]}))};
  function capture() {
    const texts=[];
    const ctx=new Proxy({measureText:s=>({width:s.length*7}),fillText:(s,x,y)=>texts.push({s,x,y})},
      {get:(o,k)=>o[k] || (()=>{})});
    return {ctx,texts};
  }
  for (const [renderer,scene] of [[two,scene2],[three,scene3]]) {
    const {ctx,texts}=capture();
    renderer.drawFrame(ctx,{scene,x:0,y:0,width:320,height:180});
    assert.ok(texts.some(t=>t.s.startsWith("1. ") && t.s.includes(scene.labels[0].text.trim().split(" ")[0]) && t.y>75),
      "numbered legend must accompany exported labels");
    for (let i=1;i<=scene.labels.length;i++)
      assert.ok(texts.some(t=>t.s.startsWith(`${i}. `) && t.y>75),`legend entry ${i} is visible`);
  }
}
test_export_legends();
