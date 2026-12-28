const assert = require("node:assert/strict");
const {spawnSync} = require("node:child_process");
const path = require("node:path");
const fs = require("node:fs");
const plot = require("../ui/geometry-plot.js");
const diagram = require("../ui/note-2d.js");
const runtime=path.join(process.env.USERPROFILE || "",".cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe");
const py=process.env.HELPIE_TEST_PYTHON || (fs.existsSync(runtime) ? runtime : "python");

function test_geometry_plot_1() {
  assert.deepEqual(plot.splitPlot([[-1,-1],null,[1,1]]),[[[-1,-1]],[[1,1]]]);
  assert.deepEqual(plot.splitPlot([[0,0],[.5,.5],[2,0],[1,1],[NaN,0]], [0,0,1,1]),
    [[[0,0],[.5,.5]],[[1,1]]]);
}
function test_geometry_plot_2() {
  const scene={version:1,shapes:[{kind:"line",points:[[0,0],[1,1]],color:"#123456",dashed:true,step:2}],
    labels:[{text:"−3/4",x:.1,y:.2,color:"#123456",step:0},{text:"x²",x:.8,y:.7,color:"#123456",step:1}]};
  assert.ok(diagram.validDiagram(scene));
  const svg=diagram.svg(scene,320,240);
  assert.ok(svg.includes('stroke-dasharray="5 4"'));
  assert.ok(svg.includes('−3') && svg.includes('>4</text>') && svg.includes('>x</text>') && svg.includes('>2</text>'));
  assert.ok(!diagram.svg(scene,320,240,{step_count:2}).includes('stroke-dasharray'));
  assert.ok(diagram.svg(scene,320,240,{step_count:3}).includes('stroke-dasharray'));
}
function test_geometry_plot_3() {
  const labels=[{text:"−3/4",x:.5,y:.5},{text:"x²",x:.5,y:.5},{text:"C",x:.5,y:.5}];
  const layout=plot.layoutLabels(labels,320,240);
  for (let i=0;i<layout.length;i++) for(let j=i+1;j<layout.length;j++) {
    const a=layout[i].box,b=layout[j].box;
    assert.ok(a.x+a.w<=b.x || b.x+b.w<=a.x || a.y+a.h<=b.y || b.y+b.h<=a.y);
  }
  const dense=plot.layoutLabels(Array.from({length:30},()=>({text:"long label",x:.5,y:.5})),320,240);
  assert.ok(dense.some(l=>l.number));
}
function test_backend_fixture() {
  const result=spawnSync(py,["-B","-c","import sys,json;sys.path.insert(0,'core');import geometry_steps;print(json.dumps(geometry_steps.solve_request('Find the area of a right triangle with legs 3 and 4')[1]))"],{cwd:path.join(__dirname,".."),encoding:"utf8"});
  assert.equal(result.status,0,result.stderr);
  const item=JSON.parse(result.stdout);
  assert.ok(diagram.validDiagram(item.scene));
  const svg=diagram.svg(item.scene,320,240);
  assert.ok(svg.includes('stroke-dasharray') && svg.includes('>A</text>'));
  assert.ok(!diagram.svg(item.scene,320,240,{step_count:1}).includes('stroke-dasharray'));
  assert.ok(diagram.svg(item.scene,320,240,{step_count:2}).includes('stroke-dasharray'));
  const areaLabel = item.scene.labels.find(label => label.text === "Area = 6");
  assert.equal(areaLabel.step, 2);
  class Node {
    constructor(tag) { this.tag=tag; this.localName=tag; this.children=[]; this.style={}; this.classList={toggle(){}}; this.events={}; }
    get firstElementChild() { return this.children[0]; }
    addEventListener(key,fn) { this.events[key]=fn; }
    appendChild(n) { this.children.push(n); return n; }
    setAttribute() {}
    replaceChildren(...nodes) { this.children=nodes; }
  }
  let lastSource="";
  global.DOMParser=class {
    parseFromString(source) {
      lastSource=source;
      return {documentElement:new Node("svg"),querySelector:()=>null};
    }
  };
  const doc={createElement:tag=>new Node(tag),importNode:n=>n};
  global.HelpieNote2d=diagram;
  const figure=diagram.mount(doc,item.scene);
  const scroll=figure.firstElementChild;
  const [minus,fit,plus]=figure.children.at(-1).children;
  assert.equal(minus.disabled,true);
  plus.onclick();
  figure.setSpeechProgress({step_count:2});
  assert.equal(scroll.firstElementChild.style.width,"125%");
  for(let n=0;n<10;n++) plus.onclick();
  assert.equal(plus.disabled,true);
  assert.equal(fit.textContent,"300%");
  scroll.events.keydown({key:"0",preventDefault(){}});
  assert.equal(scroll.firstElementChild.style.width,"100%");
  const paper=require("../ui/note-card.js").render(doc,{title:"Triangle",visual_items:[item]},null,
    {revision:1,scenes:[{visible:true,step_count:1}]});
  assert.ok(!lastSource.includes('stroke-dasharray'));
  paper.setSpeechProgress({revision:2,scenes:[{visible:true,step_count:2}]});
  assert.ok(lastSource.includes('stroke-dasharray') && lastSource.includes('diagram-guide-in'));
  paper.setSpeechProgress({revision:3,scenes:[{visible:true,step_count:2}]});
  assert.ok(!lastSource.includes('diagram-guide-in'));
  paper.setSpeechProgress({revision:4,scenes:[{visible:true,step_count:1}]});
  assert.ok(!lastSource.includes('stroke-dasharray'));
  delete global.DOMParser;
  delete global.HelpieNote2d;
}
function test_graph_rendering() {
  const svgTools=require("../ui/note-svg.js");
  const item={kind:"graph",x:.1,y:.1,width:.8,height:.7,expression:"1/x",y_range:[-5,5],
    segments:[[[0,0],[.2,.2],null,[.8,.8],[1,1]]]};
  const output=svgTools.build([item],[],400,240);
  assert.equal((output.match(/<polyline/g) || []).length,2);
  assert.ok(output.includes(">−5</text>") && output.includes(">0</text>"));
  const result=spawnSync(py,["-B","-c",
    "import sys,json;sys.path.insert(0,'core');import brain;print(json.dumps(brain._parse_visual_response('A graph [[HELPIE_VISUAL]]'+json.dumps({'version':1,'items':[{'kind':'graph','x':.1,'y':.1,'width':.8,'height':.8,'expression':'1/x'}]}))[1][0]))"],
    {cwd:path.join(__dirname,".."),encoding:"utf8"});
  assert.equal(result.status,0,result.stderr || String(result.error));
  const graph=JSON.parse(result.stdout);
  assert.ok(graph.y_range[0]<0 && graph.y_range[1]>0);
  assert.ok(graph.segments.length>=2);
  assert.ok(svgTools.build([graph],[],400,240).includes("f(x) = 1/x"));
}
test_geometry_plot_1(); test_geometry_plot_2(); test_geometry_plot_3(); test_backend_fixture(); test_graph_rendering();
console.log("Geometry plot tests passed.");
