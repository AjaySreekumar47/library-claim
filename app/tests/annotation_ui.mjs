// Offline handler regression with synthetic clicks; not a browser/accuracy test.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
const elements=new Map();
const element=id=>{
  if(!elements.has(id))elements.set(id,{value:'',checked:false,textContent:'',style:{},children:[],attrs:{},
    replaceChildren(){this.children=[];},append(node){this.children.push(node);},setAttribute(k,v){this.attrs[k]=v;},
    setPointerCapture(){},hasPointerCapture(){return true;},releasePointerCapture(){},
    getBoundingClientRect(){return {left:0,top:0,width:100,height:100};}});
  return elements.get(id);
};
globalThis.document={getElementById:element,createElementNS:()=>element(Symbol())};
globalThis.Option=class {constructor(label,value){this.value=value;}};
const source=await readFile(new URL('../src/library_claim/static/annotation.js',import.meta.url),'utf8');
const {setupAnnotations,outlineCrosses}=await import('data:text/javascript;base64,'+Buffer.from(source).toString('base64'));
let calls=0,body;
const state={revision:1,packet:{sweep:{id:'synthetic'},books:[{id:'book',title:'Synthetic'}]}};
setupAnnotations({getState:()=>state,
  getFrame:()=> 'frame',isCapturing:()=>false,endpoint:x=>x,feedback(){},render(){},
  api:async(url,request)=>{calls++;body=JSON.parse(request.body);return {state:{packet:{measurement_estimate:{issues:[]}}}};}});
element('loadMeasurementImage').onclick();
element('paperPreset').value='US Letter (portrait)';element('paperPreset').onchange();
assert.equal(element('paperWidth').value,'21.59');
assert.equal(element('paperHeight').value,'27.94');
element('paperConfirmed').checked=true;
function clickPoints(points){for(const [x,y] of points)element('measurementImage').onclick({target:element('measurementImage'),clientX:x,clientY:y});}
element('markPaper').onclick();clickPoints([[10,10],[50,10],[50,90],[10,90]]);
element('spineBook').value='book';element('markSpine').onclick();clickPoints([[55,20],[59,20],[59,80],[55,80]]);
const submit=()=>element('planarForm').onsubmit({preventDefault(){}});
await submit();
assert.equal(calls,0);
assert.match(element('annotationResult').textContent,/3 more independent straight edges \(0\/3 complete\)/);
assert.match(element('measurementPoints').textContent,/marked spines: 1/);
for(const line of [[[10,10],[10,30],[10,50],[10,70],[10,90]],[[50,10],[50,30],[50,50],[50,70],[50,90]],[[10,10],[20,10],[30,10],[40,10],[50,10]]]){
  element('markEdge').onclick();clickPoints(line);
}
await submit();
assert.equal(calls,1);assert.equal(body.planes[0].targets.length,1);
assert.equal(body.planes[0].anchor.preset,'US Letter (portrait)');
assert.match(element('annotationResult').textContent,/Backend response received/);
assert.ok(element('planarManifest').value);
const before=structuredClone(body);
element('replaceEdgeIndex').value='1';element('replaceEdge').onclick();
clickPoints([[60,10],[60,30],[60,50],[60,70],[60,90]]);
await submit();
assert.deepEqual(body.planes[0].anchor,before.planes[0].anchor);
assert.deepEqual(body.planes[0].targets,before.planes[0].targets);
assert.deepEqual(body.planes[0].straight_lines[0],before.planes[0].straight_lines[0]);
assert.notDeepEqual(body.planes[0].straight_lines[1],before.planes[0].straight_lines[1]);
state.packet.measurement_estimate={request:before};state.revision=9;
element('restoreMeasurement').onclick();element('paperConfirmed').checked=true;
await submit();
assert.equal(body.expected_revision,9);
assert.deepEqual(body.planes[0].anchor.corners,before.planes[0].anchor.corners);
assert.deepEqual(body.planes[0].targets,before.planes[0].targets);
// Restore yesterday's actual coordinates without changing the saved sweep or image.
const actual=JSON.parse(await readFile(new URL('fixtures/letter_annotation_actual.json',import.meta.url),'utf8'));
state.packet.measurement_estimate={request:actual.request};
element('restoreMeasurement').onclick();element('paperConfirmed').checked=true;
assert.match(element('outlineStatus').textContent,/Spine .*outline crosses itself/);
assert.equal(outlineCrosses(actual.request.planes[0].anchor.corners),false);
element('measurementImage').naturalWidth=960;element('measurementViewport').clientWidth=960;
element('annotationZoom').value='2';element('annotationZoom').onchange();
assert.equal(element('measurementSurface').style.width,'1920px');
// Scrolled/zoomed image origin: drag must use the displayed image rectangle.
element('measurementImage').getBoundingClientRect=()=>({left:-100,top:-50,width:1920,height:1080});
element('annotationZoom').onchange();
const handle=element('measurementOverlay').children.find(n=>n.attrs['data-handle']==='Edge 1:2');
handle.onpointerdown({pointerId:1,preventDefault(){},stopPropagation(){}});
element('measurementSurface').onpointermove({pointerId:1,clientX:860,clientY:490});
element('measurementSurface').onpointerup({pointerId:1});
await submit();
assert.deepEqual(body.planes[0].straight_lines[0][2],[.5,.5]);
assert.deepEqual(body.planes[0].straight_lines[1],actual.request.planes[0].straight_lines[1]);
assert.deepEqual(body.planes[0].anchor.corners,actual.request.planes[0].anchor.corners);
assert.deepEqual(body.planes[0].targets,actual.request.planes[0].targets);
assert.equal(body.planes[0].anchor.preset,'US Letter (portrait)');
// Zoom/redrawing cannot snap interior marks onto the endpoint guide.
element('annotationZoom').value='4';element('annotationZoom').onchange();await submit();
assert.deepEqual(body.planes[0].straight_lines[0][2],[.5,.5]);
assert.ok(element('measurementOverlay').children.some(n=>n.attrs['stroke-dasharray']==='7 5'));
function dragTo(name,p) {
  const node=element('measurementOverlay').children.find(n=>n.attrs['data-handle']===name);
  node.onpointerdown({pointerId:2,preventDefault(){},stopPropagation(){}});
  element('measurementSurface').onpointermove({pointerId:2,clientX:-100+p[0]*1920,clientY:-50+p[1]*1080});
  element('measurementSurface').onpointerup({pointerId:2});
}
dragTo('Paper:0',[.54,.04]);
const spineName=`Spine ${actual.request.planes[0].targets[0].ref_id.slice(0,8)}`;
dragTo(`${spineName}:2`,actual.request.planes[0].targets[0].points[3]);
dragTo(`${spineName}:3`,actual.request.planes[0].targets[0].points[2]);
assert.match(element('outlineStatus').textContent,/No crossed completed outline/);
await submit();
assert.ok(Math.abs(body.planes[0].anchor.corners[0][0]-.54)<1e-12);
assert.ok(Math.abs(body.planes[0].anchor.corners[0][1]-.04)<1e-12);
assert.deepEqual(body.planes[0].straight_lines[0][2],[.5,.5]);
console.log('PASS: incomplete edges visible locally; boundaries retained; complete annotation submitted.');
