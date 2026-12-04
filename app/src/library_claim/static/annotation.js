// Visual feedback only; backend geometry remains authoritative.
export function outlineCrosses(p) {
  if(p.length!==4)return false;
  const cross=(a,b,c)=>(b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]);
  const intersects=(a,b,c,d)=>cross(a,b,c)*cross(a,b,d)<=0 && cross(c,d,a)*cross(c,d,b)<=0 &&
    Math.max(Math.min(a[0],b[0]),Math.min(c[0],d[0]))<=Math.min(Math.max(a[0],b[0]),Math.max(c[0],d[0])) &&
    Math.max(Math.min(a[1],b[1]),Math.min(c[1],d[1]))<=Math.min(Math.max(a[1],b[1]),Math.max(c[1],d[1]));
  return intersects(p[0],p[1],p[2],p[3])||intersects(p[1],p[2],p[3],p[0]);
}
export function setupAnnotations({getState,getFrame,isCapturing,api,endpoint,render,feedback}) {
  const $=id=>document.getElementById(id);
  let data=null,mode='',points=[],target='',edgeIndex=null;
  const guide=text=>$('annotationGuide').textContent=text;
  const resultMessage=text=>{$('annotationResult').textContent=text;$('annotationResult').hidden=false;};
  const failure=text=>{resultMessage(text);feedback(text);};
  let attempt=0,submitting=false,editVersion=0;
  function changed() {
    editVersion++;
    $('annotationAttempt').textContent='Unsubmitted changes. Click Compute to validate the current dimensions, confirmation and marks. Previous results are not current.';
    $('annotationResult').hidden=true;
  }
  $('paperConfirmed').onchange=changed;
  $('paperPreset').onchange=()=>{
    if($('paperPreset').value==='US Letter (portrait)') {
      $('paperWidth').value='21.59';$('paperHeight').value='27.94';
    }
    $('paperConfirmed').checked=false;
    changed();
  };
  for(const id of ['paperWidth','paperHeight']) $(id).oninput=()=>{
    $('paperPreset').value='';$('paperConfirmed').checked=false;
    changed();
  };
  function ready() {
    if(isCapturing())throw Error('Click Stop voice and Stop camera before annotating this saved frame.');
    if(!data || data.sid!==getState().packet.sweep.id)throw Error('Load a saved frame from this sweep first.');
  }
  let drag=null;
  const surface=$('measurementSurface');
  function coordinates(event) {
    const r=$('measurementImage').getBoundingClientRect();
    return [Math.max(0,Math.min(1,(event.clientX-r.left)/r.width)),Math.max(0,Math.min(1,(event.clientY-r.top)/r.height))];
  }
  function resizeView() {
    const image=$('measurementImage');
    const base=Math.min(image.naturalWidth||960,$('measurementViewport').clientWidth||960);
    surface.style.width=`${base*Number($('annotationZoom').value||1)}px`;draw();
  }
  $('annotationZoom').onchange=resizeView;
  $('measurementImage').onload=resizeView;
  function draw() {
    const svg=$('measurementOverlay');svg.replaceChildren();
    const rect=$('measurementImage').getBoundingClientRect(),w=rect.width||960,h=rect.height||540;
    svg.setAttribute('viewBox',`0 0 ${w} ${h}`);
    function shape(tag,attrs,text) {
      const node=document.createElementNS('http://www.w3.org/2000/svg',tag);
      for(const [key,value] of Object.entries(attrs))node.setAttribute(key,String(value));
      if(text)node.textContent=text;svg.append(node);return node;
    }
    const groups=data?[
      {p:data.corners,name:'Paper',color:'#ffcc00',closed:true},
      ...data.lines.map((p,i)=>({p,name:`Edge ${i+1}`,color:'#00eaff',edge:true})),
      ...data.targets.map(t=>({p:t.points,name:`Spine ${t.ref_id.slice(0,8)}`,color:'#fa80ff',closed:true})),
      {p:points,name:'Current',color:'#ffffff',closed:false}]:[];
    const warnings=[];
    for(const group of groups) {
      const crossed=group.closed&&outlineCrosses(group.p),color=crossed?'#ff4343':group.color;
      if(crossed)warnings.push(`${group.name}: outline crosses itself. Drag corners into perimeter order.`);
      if(group.p.length>1)shape(group.closed&&group.p.length===4?'polygon':'polyline',{
        points:group.p.map(([x,y])=>`${x*w},${y*h}`).join(' '),fill:'none',stroke:color,'stroke-width':2});
      if(group.edge&&group.p.length>1) {
        const a=group.p[0],b=group.p.at(-1);
        shape('line',{x1:a[0]*w,y1:a[1]*h,x2:b[0]*w,y2:b[1]*h,stroke:'#fff','stroke-width':1.5,'stroke-dasharray':'7 5'});
      }
      group.p.forEach(([x,y],index)=>{
        const circle=shape('circle',{cx:x*w,cy:y*h,r:6,fill:color,stroke:'#111','stroke-width':1,'data-handle':`${group.name}:${index}`});
        circle.onpointerdown=event=>{try {
          ready();event.preventDefault();event.stopPropagation();
          drag={group:group.p,index,pointer:event.pointerId};surface.setPointerCapture(event.pointerId);
          guide(`Moving ${group.name} point ${index+1}. Release to retain this actual mark locally; Compute saves it to the sweep.`);
        }catch(e){failure(e.message);}};
        circle.onclick=event=>{event.preventDefault();event.stopPropagation();};
        shape('text',{x:x*w+9,y:y*h-8,fill:color,'font-size':12,stroke:'#111','stroke-width':3,'paint-order':'stroke'},`${group.name} ${index+1}`);
      });
    }
    $('outlineStatus').textContent=warnings.join(' ')||'No crossed completed outline detected. This is not a calibration pass.';
    $('measurementPoints').textContent=data?`Paper: ${data.corners.length}/4 corners; independent edges: ${data.lines.length}/3; marked spines: ${data.targets.length}. Current points: ${points.length}`:'';
  }
  surface.onpointermove=event=>{
    const [x,y]=coordinates(event);
    $('annotationCrossX').style.cssText=`display:block;top:${y*100}%;`;
    $('annotationCrossY').style.cssText=`display:block;left:${x*100}%;`;
    if(drag&&drag.pointer===event.pointerId) {
      try {ready();drag.group[drag.index]=[x,y];changed();draw();}catch(e){failure(e.message);drag=null;}
    }
  };
  const endDrag=event=>{
    if(drag&&drag.pointer===event.pointerId){drag=null;if(surface.hasPointerCapture(event.pointerId))surface.releasePointerCapture(event.pointerId);}
  };
  surface.onpointerup=endDrag;surface.onpointercancel=endDrag;
  surface.onpointerleave=()=>{if(!drag){$('annotationCrossX').style.display='none';$('annotationCrossY').style.display='none';}};
  $('loadMeasurementImage').onclick=()=>{try {
    if(isCapturing())throw Error('Click Stop voice and Stop camera first. Keep this same sweep open.');
    if(!getFrame())throw Error('Click a saved-frame thumbnail first.');
    data={sid:getState().packet.sweep.id,frame:getFrame(),corners:[],lines:[],targets:[]};points=[];mode='';
    changed();
    resultMessage('');$('planarManifest').value='';
    $('measurementImage').src=endpoint(`/frames/${data.frame}`);$('measurementImage').hidden=false;
    $('spineBook').replaceChildren(...getState().packet.books.map(b=>new Option(`${b.title||'Unread title'} (${b.id.slice(0,8)})${b.excluded?' — excluded':''}`,b.id)));
    guide('Click Mark paper corners, then top-left, top-right, bottom-right, bottom-left.');draw();
  } catch(e){failure(e.message);}};
  $('restoreMeasurement').onclick=()=>{try {
    if(isCapturing())throw Error('Stop voice and camera first.');
    const plane=getState().packet.measurement_estimate?.request?.planes?.[0];
    if(!plane)throw Error('No saved measurement annotation in this sweep.');
    data={sid:getState().packet.sweep.id,frame:plane.anchor.frame_ref,corners:structuredClone(plane.anchor.corners),lines:structuredClone(plane.straight_lines),targets:structuredClone(plane.targets)};
    points=[];mode='';edgeIndex=null;
    changed();
    $('measurementImage').src=endpoint(`/frames/${data.frame}`);$('measurementImage').hidden=false;
    $('paperWidth').value=String(Number((Number(plane.anchor.width_m)*100).toFixed(8)));$('paperHeight').value=String(Number((Number(plane.anchor.height_m)*100).toFixed(8)));
    $('paperPreset').value=plane.anchor.preset||'';$('paperConfirmed').checked=false;
    $('spineBook').replaceChildren(...getState().packet.books.map(b=>new Option(`${b.title||'Unread title'} (${b.id.slice(0,8)})`,b.id)));
    $('planarManifest').value=JSON.stringify(getState().packet.measurement_estimate.request,null,2);
    resultMessage('Saved annotation restored. Replace only the failed groups, reconfirm the reference, and Compute. Submission uses the current inventory revision.');draw();
  }catch(e){failure(e.message);}};
  function start(next,replacement=null) {try {ready();mode=next;points=[];target=$('spineBook').value;edgeIndex=replacement;
    if(mode==='spine'&&!target)throw Error('No saved book records available.');
    if(mode==='edge'&&edgeIndex===null&&data.lines.length>=3)throw Error('Three edges already marked. Select an edge group and click Replace selected edge; other marks will be retained.');
    guide(mode==='edge'?'Click one visible straight edge: first endpoint, THREE real interior points in order, then opposite endpoint. Repeat on three independent edges spanning the paper and books.':
      'Click TOP-LEFT, TOP-RIGHT, BOTTOM-RIGHT, BOTTOM-LEFT of '+(mode==='paper'?'the paper.':'the selected spine face.'));draw();
  }catch(e){failure(e.message);}}
  $('markPaper').onclick=()=>start('paper');$('markEdge').onclick=()=>start('edge');$('markSpine').onclick=()=>start('spine');
  $('replaceEdge').onclick=()=>{
    const index=Number($('replaceEdgeIndex').value);
    if(!data?.lines[index]){failure('That edge group does not exist yet; use Mark a straight edge.');return;}
    start('edge',index);
  };
  $('undoMeasurementPoint').onclick=()=>{points.pop();changed();draw();};
  $('removeSpine').onclick=()=>{if(data)data.targets=data.targets.filter(t=>t.ref_id!==$('spineBook').value);points=[];mode='';changed();draw();};
  $('clearMeasurementPoints').onclick=()=>{if(data){data.corners=[];data.lines=[];data.targets=[];}points=[];mode='';changed();draw();guide('All annotations cleared; mark the paper again.');};
  $('measurementImage').onclick=event=>{try {ready();if(!mode)throw Error('Choose Mark paper, Mark a straight edge, or Mark this spine.');
    points.push(coordinates(event));changed();
    if(points.length===(mode==='edge'?5:4)) {
      if(mode==='paper')data.corners=points;
      if(mode==='edge') {if(edgeIndex===null)data.lines.push(points);else data.lines[edgeIndex]=points;}
      if(mode==='spine')data.targets=[...data.targets.filter(t=>t.ref_id!==target),{kind:'book',ref_id:target,points}];
      points=[];mode='';guide('Boundary saved locally. Mark the next edge/spine, or Compute supported measurements when ready.');
    }draw();
  }catch(e){failure(e.message);}};
  async function compute(event) {
    event.preventDefault();if(submitting)return;
    const tag=`Attempt ${++attempt} at ${new Date().toLocaleTimeString()}`;
    let sent=false;
    feedback('');$('annotationResult').hidden=false;resultMessage('Checking annotation…');
    $('annotationAttempt').textContent=`${tag}: checking ${$('paperWidth').value} × ${$('paperHeight').value} cm; confirmation ${$('paperConfirmed').checked?'checked':'NOT checked'}. No request sent yet.`;
    try {ready();
    const missing=[];
    if(!$('paperConfirmed').checked)missing.push('Check the confirmation for reference dimensions, coplanarity and book mapping.');
    if(points.length)missing.push(`Finish the current ${mode} boundary (${points.length}/${mode==='edge'?5:4} points).`);
    if(data.corners.length!==4)missing.push(`Mark paper corners (${data.corners.length}/4 complete).`);
    if(data.lines.length!==3)missing.push(`Mark ${3-data.lines.length} more independent straight edges (${data.lines.length}/3 complete): click "2. Mark a straight edge (5 points)" for each edge, then its endpoint, three visible interior points and opposite endpoint.`);
    if(!data.targets.length)missing.push('Select a book and use "3. Mark this spine (4 corners)" to mark its boundary.');
    if(missing.length)throw Error('Not computed or saved to the sweep. '+missing.join(' ')+' Completed boundaries remain in this page.');
    const width=Number((Number($('paperWidth').value)/100).toFixed(10)),height=Number((Number($('paperHeight').value)/100).toFixed(10));
    if(!(width>0&&height>0))throw Error('Enter positive known reference dimensions.');
    const body={expected_revision:getState().revision,confirm_book_frame_links:true,planes:[{id:'manual-spines',
      anchor:{frame_ref:data.frame,preset:$('paperPreset').value||null,description:($('paperPreset').value||'Custom rectangle')+'; user-confirmed flat reference',width_m:width,height_m:height,
        dimension_source:'User-confirmed paper specification, not book ground truth',corners:data.corners},
      coplanar_note:'User confirms the flat paper face and marked spine faces share a plane. Estimates from manually marked boundaries.',
      straight_lines:data.lines,targets:data.targets}]};
    $('planarManifest').value=JSON.stringify(body,null,2);$('runPlanar').disabled=true;submitting=true;sent=true;resultMessage('Computing and saving measurement evidence…');
    const submitted=`${Number((width*100).toFixed(8))} × ${Number((height*100).toFixed(8))} cm; frame ${data.frame}; revision ${body.expected_revision}`;
    $('annotationAttempt').textContent=`${tag}: POST /measurements sent — ${submitted}. Waiting for backend (15-second timeout).`;
    const submittedEditVersion=editVersion;
    const result=await api(endpoint('/measurements'),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});render(result.state);
    $('annotationAttempt').textContent=`${tag}: HTTP ${result.http_status||200} — saved at revision ${result.state.revision}. Submitted ${submitted}. ${submittedEditVersion===editVersion?'Result for the submitted current marks.':'You changed inputs while waiting: this response is for the EARLIER marks, not your current edits.'}`;
    $('annotationResult').hidden=false;
    const issues=result.state.packet.measurement_estimate?.issues||[];
    const diagnostics=result.state.packet.measurement_estimate?.diagnostics||[];
    const checks=diagnostics.flatMap(d=>d.edge_checks.map(c=>`${c.passed?'PASS':'FAIL'} ${c.message}`));
    const message='Backend response received; measurement evidence saved. Unsupported dimensions remain blank. '+checks.join(' ')+' '+issues.map(i=>i.reason).join(' ');
    guide(message);resultMessage(message);
  }catch(e){$('annotationResult').hidden=false;resultMessage(e.message);feedback(e.message);
    $('annotationAttempt').textContent=`${tag}: ${sent?'request failed or response unavailable; check the latest backend-saved state before retrying':'blocked locally; NO request sent'}. Marks retained. ${e.message}`;
  }finally{submitting=false;$('runPlanar').disabled=false;}
  }
  $('runPlanar').onclick=compute;
  $('planarForm').onsubmit=compute;
}
