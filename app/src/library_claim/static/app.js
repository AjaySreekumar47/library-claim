import {setupAnnotations} from './annotation.js';
const $ = id => document.getElementById(id);
let state, socket, mic, camera, context, captureNode, sourceNode, cameraTimer, liveReady = false, credentialsAvailable = false;
let selectedId = '', selectedFrame = '', editingId = '', editRevision = 0, editOriginal = {}, nextAudio = 0, pollTimer, busyFrame = false;
const playing = new Set();
const knownFrames = new Map();
let captureSession = '', captureStart = 0, lastCapture = 0;
const comparisonBooks = new Set();
let itemComparables = {};

function el(tag, text, cls) { const node = document.createElement(tag); if (text !== undefined) node.textContent = text; if (cls) node.className = cls; return node; }
function feedback(text = '') { $('feedback').textContent = text; }
function status(text) { $('connection').textContent = text; }
function send(payload) {
  if (socket?.readyState !== WebSocket.OPEN || !liveReady) return false;
  if (socket.bufferedAmount > 512000) { feedback('Connection is behind. Pause speaking or moving the camera.'); return false; }
  socket.send(JSON.stringify(payload)); return true;
}
async function api(path, options = {}) {
  const measurement=path.endsWith('/measurements');
  const controller=measurement?new AbortController():null;
  const timer=controller?setTimeout(()=>controller.abort(),15000):null;
  try {
    const response = await fetch(path, controller?{...options,signal:controller.signal}:options);
    if (!response.ok) {
      if(measurement) {
        const error=await response.json().catch(()=>({}));
        const detail=Array.isArray(error.detail)?error.detail.map(d=>`${d.loc.join('.')}: ${d.msg}`).join(' '):error.detail;
        throw new Error(`Backend rejected measurement (HTTP ${response.status}). ${detail||'Check frame evidence and inventory revision.'}`);
      }
      if (response.status === 409) throw new Error('Inventory changed. Refreshing; review your correction and save again.');
      throw new Error('Request could not be saved. Check the record, evidence and server.');
    }
    const result=await response.json();
    return measurement?{...result,http_status:response.status}:result;
  } catch(error) {
    if(controller?.signal.aborted)throw new Error('Measurement response timed out after 15 seconds. Marks retained. The backend may have saved the attempt; check the last backend-saved measurement before retrying.');
    throw error;
  } finally {if(timer)clearTimeout(timer);}
}
const endpoint = suffix => `/api/sweeps/${state.packet.sweep.id}${suffix}`;
function render(next) {
  if (state && next.packet.sweep.id === state.packet.sweep.id && next.revision < state.revision) return;
  state = next;
  localStorage.setItem('librarySweepId', state.packet.sweep.id);
  const packet = state.packet;
  if (packet.measurement_estimate) {
    const m=packet.measurement_estimate,a=m.request?.planes?.[0]?.anchor;
    $('planarStatus').textContent = `Last backend-saved attempt: ${m.created_at||'time unavailable'}; submitted revision ${m.request?.expected_revision}; reference ${a?Number((Number(a.width_m)*100).toFixed(8))+' x '+Number((Number(a.height_m)*100).toFixed(8))+' cm':'unknown'}; frame ${a?.frame_ref||'unknown'}. This is not a result for unsubmitted edits. ${m.issues.map(i=>i.reason).join(' ')}`;
  }
  if (packet.measurement_assessment) {
    const assessment = packet.measurement_assessment;
    $('measurementStatus').textContent = `Assessed ${assessment.assessed_at}: unsupported capture. ${assessment.frame_refs.length} evidence frames retained. Dimensions and confidence remain unknown; see review queue.`;
  }
  if (!$('priceCountry').value) $('priceCountry').value = packet.sweep.country;
  if (!$('priceCurrency').value) $('priceCurrency').value = packet.sweep.currency;
  $('revision').textContent = `Revision ${state.revision}`;
  $('savedLocale').textContent = packet.sweep.country && packet.sweep.currency ? `Saved locale: ${packet.sweep.country} / ${packet.sweep.currency}` : 'Locale not confirmed — tell the live guide the country and currency.';
  $('testerLink').href = `/tester?sweep=${encodeURIComponent(packet.sweep.id)}`;
  $('inventorySummary').textContent = state.inventory_summary.text;
  $('records').replaceChildren();
  for (const sighting of packet.unresolved_observations || []) {
    if (sighting.resolved_record_id) continue;
    const card = el('article', undefined, 'record');
    card.append(el('h3', 'Unresolved sighting — not counted'));
    card.append(el('p', sighting.candidate.title || sighting.candidate.description || 'Unreadable identity'));
    card.append(el('p', sighting.reason));
    const evidence = el('a', 'View saved evidence');
    evidence.href = endpoint(`/frames/${sighting.frame_ref}`); evidence.target = '_blank';
    card.append(evidence); $('records').append(card);
    const resolve = async (args) => {
      try { const result = await api(endpoint('/edits'), {method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({operation_id:crypto.randomUUID(),expected_revision:state.revision,action:'resolve_sighting',args:{observation_id:sighting.id,...args}})});
        render(result.state);
      } catch (error) { feedback(error.message); }
    };
    const distinct = el('button','Confirm a distinct physical copy'); distinct.type='button';
    distinct.onclick=() => { if (confirm('Confirm this is an additional physical copy, not another view of an existing record?')) void resolve({distinct:true}); };
    const link = el('button','Link to selected inventory record'); link.type='button';
    link.onclick=() => { if (!selectedId) {feedback('Select the existing inventory row first.');return;} void resolve({record_id:selectedId}); };
    card.append(distinct,link);
  }
  for (const record of [...packet.books, ...packet.items]) {
    const book = Object.hasOwn(record, 'title');
    const card = el('article', undefined, `record${selectedId === record.id ? ' selected' : ''}`);
    card.append(el('h3', (book ? record.title : record.description) || (book ? 'Unread title' : 'Unspecified object')));
    if (record.excluded) card.append(el('p', `EXCLUDED from claim: ${record.exclusion_reason}`));
    card.append(el('p', `${book ? 'Book' : 'Non-book'} · ${record.id.slice(0, 8)} · ${book ? (record.shelf || 'Shelf unknown') : (record.category || 'Category unknown')}`, 'muted'));
    if (book && record.author) card.append(el('p', record.author));
    if (book) card.append(el('p', `Spine height: ${record.spine_height_cm ?? 'unknown'} cm; thickness: ${record.spine_thickness_cm ?? 'unknown'} cm`));
    card.append(el('p', record.frame_ref ? `Saved evidence: ${record.frame_ref.slice(0, 8)}` : 'User statement · no frame attached', 'muted'));
    const tools = el('div', undefined, 'record-tools');
    if (book) {
      const label = el('label', 'Include in 10-book comparison'), checkbox = el('input');
      checkbox.type = 'checkbox'; checkbox.checked = comparisonBooks.has(record.id);
      checkbox.onchange = () => { if (checkbox.checked) comparisonBooks.add(record.id); else comparisonBooks.delete(record.id); };
      label.append(checkbox); card.append(label);
      card.append(el('p', `Replacement: ${record.replacement_cost.amount ?? 'unknown'} ${record.replacement_cost.currency || ''}; used: ${record.used_value.amount ?? 'unknown'} ${record.used_value.currency || ''}`));
    } else {
      card.append(el('p', `Replacement range: ${record.replacement_cost.low ?? 'unknown'} – ${record.replacement_cost.high ?? 'unknown'} ${record.replacement_cost.currency || ''}`));
      const comparable = el('button', 'Select comparable offers', 'secondary');
      comparable.onclick = () => {
        const ids = prompt('Enter 2–5 eBay REST offer IDs, comma separated (v1|listing|variation). Choose new replacements matching the visible item.');
        if (!ids) return;
        const rationale = prompt('Explain why these are suitable replacements based on visible features.'); if (!rationale) return;
        const features = prompt('Enter at least two distinct matching phrases, comma separated. Each must appear in the inventory description/category and every listing (for example material and category).'); if (!features) return;
        itemComparables[record.id] = {offer_ids: ids.split(',').map(s => s.trim()), rationale, matching_features: features.split(',').map(s => s.trim())};
        feedback('Comparable selection ready for the next pricing run. Prices will be fetched from the source.');
      };
      tools.append(comparable);
      if (/\b(art|artwork|portrait|painting)\b/i.test(record.category + ' ' + record.description) && record.is_print === null) card.append(el('p', 'Is this a print? Set is_print in Edit fields, or tell the voice guide. Otherwise it needs appraisal.'));
    }
    for (const value of [record.replacement_cost, ...(book ? [record.used_value] : [])]) {
      for (const offer of value.provenance || []) {
        const link = el('a', `${offer.condition} offer · ${offer.country} ${offer.amount} ${offer.currency} · retrieved ${offer.retrieved_at}`);
        link.href = offer.url; link.target = '_blank'; link.rel = 'noopener'; card.append(link);
      }
    }
    for (const comparison of (packet.country_comparisons || []).filter(c => c.record_id === record.id)) {
      card.append(el('p', `${comparison.country} comparison: replacement ${comparison.replacement_cost.amount ?? 'unknown'}, used ${comparison.used_value.amount ?? 'unknown'} ${comparison.currency}. ${comparison.reason}`));
    }
    const select = el('button', selectedId === record.id ? 'Selected for voice correction' : 'Select for correction', 'secondary');
    select.onclick = () => { selectedId = record.id; send({type: 'focus', record_id: selectedId}); render(state); };
    const edit = el('button', 'Edit fields', 'secondary'); edit.onclick = () => openEditor(record, book);
    tools.append(select, edit);
    const sources = packet.observation_sources.filter(s => s.record_id === record.id && s.frame_ref);
    card.append(el('p', `${new Set(sources.map(s => s.frame_ref)).size} evidence views · physical count provisional`, 'muted'));
    if (book) {
      const check = (packet.catalog_checks || []).find(c => c.record_id === record.id);
      const stale = check && (check.observed_title !== record.title || check.observed_author !== record.author);
      card.append(el('p', `Catalog: ${stale ? 'stale after correction' : (check?.status || 'pending')}`, 'muted'));
      if (check) {
        const catalogLink = el('a', 'Catalog query'); catalogLink.href = check.source_url; catalogLink.target = '_blank'; catalogLink.rel = 'noopener';
        card.append(catalogLink, el('p', check.retrieved_at ? `Retrieved ${check.retrieved_at}` : 'No response retrieved', 'muted'));
      }
      const verify = el('button', 'Check catalog', 'secondary'); verify.disabled = !record.title;
      verify.onclick = async () => { verify.disabled = true; try { const result = await api(endpoint(`/books/${record.id}/catalog`), {method: 'POST'}); render(result.state); } catch (error) { feedback(error.message); } finally { verify.disabled = false; } };
      tools.append(verify);
    }
    if (record.frame_ref) { const link = el('a', 'View evidence', 'button secondary'); link.href = endpoint(`/frames/${record.frame_ref}`); link.target = '_blank'; link.rel = 'noopener'; tools.append(link); }
    card.append(tools); $('records').append(card);
  }
  if (!packet.books.length && !packet.items.length && !(packet.unresolved_observations || []).length) $('records').append(el('p', 'No observations yet. Nothing is prefilled.', 'empty'));
  for (const frame of [...state.recent_frames, ...packet.frames]) knownFrames.set(frame.ref, frame);
  renderFrames();
  $('amendments').replaceChildren();
  for (const amendment of packet.amendments.slice(-6).reverse()) {
    const text = Object.entries(amendment.after).map(([key, value]) => `${key}: ${value ?? 'unknown'}`).join('; ');
    $('amendments').append(el('p', `Saved r${amendment.revision} · ${amendment.record_id.slice(0, 8)} · ${text}`));
  }
  if (!packet.amendments.length) $('amendments').textContent = 'No corrections saved.';
  $('stages').replaceChildren();
  $('reviewQueue').replaceChildren();
  for (const entry of packet.review_queue) $('reviewQueue').append(el('p', `${entry.ref_id.slice(0, 8)}: ${entry.reason}`, 'muted'));
  for (const [name, description] of Object.entries(state.stages)) $('stages').append(el('dt', name.replaceAll('_', ' ')), el('dd', description));
  $('export').href = endpoint('/export'); $('export').hidden = false;
  $('captureExport').href = endpoint('/capture-export'); $('captureExport').hidden = false;
  if (!liveReady) renderTranscript(state.transcript);
}
function renderTranscript(turns) {
  $('transcript').replaceChildren();
  for (const turn of turns) appendTurn(turn.speaker, turn.text);
}
function appendTurn(speaker, text) { const turn = el('div', undefined, 'turn'); turn.append(el('strong', speaker === 'user' ? 'You' : 'Guide'), el('p', text)); $('transcript').append(turn); $('transcript').scrollTop = $('transcript').scrollHeight; }
function renderFrames() {
  const frames = [...knownFrames.values()].sort((a, b) => a.captured_at.localeCompare(b.captured_at));
  $('frames').replaceChildren(); $('frameChoice').replaceChildren(new Option('No frame selected', ''));
  for (const frame of frames) $('frameChoice').append(new Option(frame.ref.slice(0, 8), frame.ref));
  const wallSelection = new Set([...$('measurementFrames').selectedOptions].map(o => o.value));
  $('measurementFrames').replaceChildren();
  for (const frame of frames) {
    const option = new Option(`${frame.ref.slice(0, 8)} · ${frame.captured_at}`, frame.ref);
    option.selected = wallSelection.has(frame.ref); $('measurementFrames').append(option);
  }
  for (const frame of frames.slice(-6)) {
    const button = el('button', undefined, frame.ref === selectedFrame ? 'selected' : '');
    button.type = 'button'; button.setAttribute('aria-label', `Select saved frame ${frame.ref.slice(0, 8)}`);
    const image = el('img'); image.src = endpoint(`/frames/${frame.ref}`); image.alt = 'Saved sweep frame';
    button.append(image, el('span', frame.ref.slice(0, 8)));
    button.onclick = () => { selectedFrame = frame.ref; renderFrames(); };
    $('frames').append(button);
  }
  $('frameChoice').value = selectedFrame;
}
$('frameChoice').onchange = () => { selectedFrame = $('frameChoice').value; renderFrames(); };
async function refresh() { if (state) render(await api(endpoint(''))); }
async function createSweep(asDemo = false) {
  await stopVoice(); stopCamera(); knownFrames.clear(); selectedFrame = ''; selectedId = '';
  state = null;
  $('planarForm').reset(); $('planarStatus').textContent=''; $('annotationResult').textContent=''; $('measurementImage').hidden=true; $('measurementPoints').textContent='';
  $('measurementForm').reset(); $('measurementStatus').textContent = 'No readiness assessment recorded.';
  comparisonBooks.clear(); itemComparables = {};
  for (const id of ['priceCountry', 'priceCurrency', 'secondCountry', 'secondCurrency', 'appraisalThreshold']) $(id).value = '';
  const created = await api(asDemo ? '/api/demos' : '/api/sweeps', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({device: navigator.userAgent})});
  render(asDemo ? created.state : created);
  $('finishDemo').disabled = !asDemo; $('demoExport').hidden = true;
  $('demoStatus').textContent = asDemo ? `Small live demo started ${created.demo.started_at}. Start voice and camera; preserve the continuous external recording.` : '';
  status('Workspace ready. Start voice or collect observations manually.');
}
function toBase64(buffer) { let text = ''; for (const byte of new Uint8Array(buffer)) text += String.fromCharCode(byte); return btoa(text); }
function clearPlayback() { for (const node of playing) { try { node.stop(); } catch {} } playing.clear(); nextAudio = 0; if ('speechSynthesis' in window) window.speechSynthesis.cancel(); }
function play(message) {
  if (!context) return;
  const bytes = Uint8Array.from(atob(message.data), c => c.charCodeAt(0));
  const pcm = new DataView(bytes.buffer), rate = Number(/rate=(\d+)/.exec(message.mime_type)?.[1] || 24000);
  const buffer = context.createBuffer(1, bytes.length / 2, rate), samples = buffer.getChannelData(0);
  for (let n = 0; n < samples.length; n++) samples[n] = pcm.getInt16(n * 2, true) / 32768;
  const node = context.createBufferSource(); node.buffer = buffer; node.connect(context.destination);
  playing.add(node); node.onended = () => playing.delete(node);
  const start = Math.max(context.currentTime, nextAudio); node.start(start); nextAudio = start + buffer.duration;
}
async function startVoice() {
  feedback(); $('start').disabled = true;
  try {
    if (!navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode) throw new Error('Use a current browser on localhost with microphone access.');
    context = new AudioContext(); await context.resume();
    mic = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: true, noiseSuppression: true}, video: false});
    const workletURL = new URL('/static/capture-worklet.js', location.origin);
    const workletResponse = await fetch(workletURL, {cache: 'no-store'});
    const workletType = workletResponse.headers.get('content-type') || 'missing';
    if (!workletResponse.ok || !/^(text|application)\/javascript\b/i.test(workletType)) {
      throw new Error(`Microphone module response: HTTP ${workletResponse.status}, type ${workletType}. Restart the updated server and refresh this page.`);
    }
    try {
      await context.audioWorklet.addModule(workletURL.href);
    } catch {
      throw new Error('The browser could not load the microphone module. Open this app directly at http://127.0.0.1:4180 in Chrome or Edge, refresh, and retry. If it persists, share the browser Console error for capture-worklet.js.');
    }
    status('Connecting live guide…');
    socket = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}${endpoint('/live')}`);
    await new Promise((resolve, reject) => {
      const timeout = setTimeout(() => reject(new Error('Live connection timed out. Check the server credentials and network.')), 25000);
      socket.onmessage = event => {
        const message = JSON.parse(event.data);
        if (message.type === 'ready') { clearTimeout(timeout); liveReady = true; resolve(); }
        else if (message.type === 'state') render(message.state);
        else if (message.type === 'audio') play(message);
        else if (message.type === 'inventory_count') {
          clearPlayback(); render(message.state); renderTranscript(message.state.transcript); $('partial').textContent = '';
          feedback(message.summary.text);
          if ('speechSynthesis' in window) {
            window.speechSynthesis.cancel();
            window.speechSynthesis.speak(new SpeechSynthesisUtterance(message.summary.text));
          } else feedback(`${message.summary.text} Browser speech is unavailable; the stored count is shown above.`);
        }
        else if (message.type === 'interrupted') clearPlayback();
        else if (message.type === 'transcript') { if (message.final) { appendTurn(message.speaker, message.text); $('partial').textContent = ''; } else $('partial').textContent = `${message.speaker === 'user' ? 'You' : 'Guide'}: ${message.text}`; }
        else if (message.type === 'frame_saved') { knownFrames.set(message.frame.ref, message.frame); if (!selectedFrame) selectedFrame = message.frame.ref; renderFrames(); }
        else if (message.type === 'saved') status(`Saved ${message.action === 'exclude' ? 'exclusion' : message.action === 'correct' ? 'correction' : 'observation'} · revision ${message.revision}`);
        else if (message.type === 'error') { feedback(message.message); if (!liveReady) { clearTimeout(timeout); reject(new Error(message.message)); } }
        else if (message.type === 'notice') feedback(message.message);
        else if (message.type === 'analysis') $('analysisStatus').textContent = message.message;
      };
      socket.onerror = () => { clearTimeout(timeout); reject(new Error('Live connection failed.')); };
      socket.onclose = () => { clearTimeout(timeout); if (!liveReady) reject(new Error('Live connection closed.')); void stopVoice(); };
    });
    captureNode = new AudioWorkletNode(context, 'sweep-microphone');
    sourceNode = context.createMediaStreamSource(mic); sourceNode.connect(captureNode); captureNode.connect(context.destination);
    captureNode.port.onmessage = event => send({type: 'audio', data: toBase64(event.data)});
    $('stop').disabled = false; $('send').disabled = false;
    send({type: 'camera', enabled: Boolean(camera)});
    if (selectedId) send({type: 'focus', record_id: selectedId});
    send({type: 'text', text: 'Please guide this library sweep. First ask which country and currency to use if they are not saved. Then ask which shelf to start with. Do not add inventory until I show actual contents.'});
    status('Voice connected. Speak naturally; select a record before correcting it.');
  } catch (error) { feedback(error.message); await stopVoice(); }
}
async function stopVoice() {
  liveReady = false;
  const current = socket; socket = null;
  if (current) { current.onclose = null; if (current.readyState === WebSocket.OPEN) current.send(JSON.stringify({type: 'stop'})); current.close(); }
  mic?.getTracks().forEach(track => track.stop()); mic = null;
  sourceNode?.disconnect(); captureNode?.disconnect(); sourceNode = captureNode = null;
  clearPlayback(); const previous = context; context = null; if (previous && previous.state !== 'closed') await previous.close();
  $('start').disabled = !credentialsAvailable; $('stop').disabled = true; $('send').disabled = true; $('partial').textContent = '';
  if (state) status('Voice stopped. Inventory is saved; camera may still be on.');
}
async function toggleCamera() {
  if (camera) { stopCamera(); return; }
  try {
    camera = await navigator.mediaDevices.getUserMedia({video: {facingMode: {ideal: 'environment'}, width: {ideal: 1920}, height: {ideal: 1080}}, audio: false});
    captureSession = crypto.randomUUID(); captureStart = performance.now(); lastCapture = 0;
    $('preview').srcObject = camera; $('preview').hidden = false; $('cameraHint').hidden = true;
    await $('preview').play(); $('camera').textContent = 'Stop camera'; $('cameraState').textContent = 'Camera on'; $('snapshot').disabled = false;
    send({type: 'camera', enabled: true});
    cameraTimer = setInterval(() => {
      const interval = $('denseCapture').checked ? 500 : 1500;
      if ((liveReady || $('denseCapture').checked) && performance.now() - lastCapture >= interval) { lastCapture = performance.now(); void saveFrame(true); }
    }, 100);
  } catch { stopCamera(); feedback('Camera access failed. Check browser permissions and try again.'); }
}
function stopCamera() {
  clearInterval(cameraTimer); camera?.getTracks().forEach(track => track.stop()); camera = null;
  $('preview').srcObject = null; $('preview').hidden = true; $('cameraHint').hidden = false;
  $('camera').textContent = 'Show camera'; $('cameraState').textContent = 'Camera off'; $('snapshot').disabled = true; send({type: 'camera', enabled: false});
}
async function saveFrame(streaming = false) {
  if (busyFrame || !camera || !$('preview').videoWidth) return;
  busyFrame = true;
  try {
    const video = $('preview'), canvas = document.createElement('canvas');
    const dense = $('denseCapture').checked;
    const scale = Math.min(1, (dense ? 1920 : 960) / video.videoWidth, Math.sqrt(4000000/(video.videoWidth*video.videoHeight))); canvas.width = Math.floor(video.videoWidth * scale); canvas.height = Math.floor(video.videoHeight * scale);
    const elapsed = ((performance.now()-captureStart)/1000).toFixed(6);
    canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', .85));
    if (streaming && liveReady && !dense) send({type: 'frame', data: toBase64(await blob.arrayBuffer()), capture_session_id: captureSession, capture_elapsed_s: elapsed});
    else {
      const frame = await api(endpoint('/frames'), {method: 'POST', headers: {'Content-Type': 'image/jpeg', 'X-Capture-Session': captureSession, 'X-Capture-Elapsed-S': elapsed}, body: blob});
      knownFrames.set(frame.ref, frame); if (!streaming) selectedFrame = frame.ref; renderFrames();
      if (streaming && liveReady) send({type: 'saved_frame', ref: frame.ref});
      if (!streaming) status(`Frame ${frame.ref.slice(0, 8)} saved locally.`);
    }
  } catch (error) { feedback(error.message); } finally { busyFrame = false; }
}
async function edit(action, args, revision = state.revision) {
  try {
    const result = await api(endpoint('/edits'), {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({operation_id: crypto.randomUUID(), expected_revision: revision, action, args})});
    render(result.state); status(`Saved ${action === 'correct' ? 'correction' : 'observation'} · revision ${result.revision}`); return true;
  } catch (error) { feedback(error.message); await refresh(); return false; }
}
function openEditor(record, book) {
  editingId = record.id; editRevision = state.revision; editOriginal = {...record}; $('editingId').textContent = record.id; $('editFields').replaceChildren();
  for (const key of (book ? ['title', 'author', 'edition', 'isbn', 'shelf', 'position', 'appraisal_note'] : ['category', 'description', 'brand_model'])) {
    const label = el('label', key.replaceAll('_', ' ')), input = el('input'); input.name = key; input.value = record[key] ?? ''; input.maxLength = 2000;
    if (key === 'position') { input.type = 'number'; input.min = '0'; input.step = '1'; }
    label.append(input); $('editFields').append(label);
  }
  if (!book) {
    const label = el('label', 'Is this art/portrait a print?'), input = el('select'); input.name = 'is_print';
    input.append(new Option('Unknown / not applicable', ''), new Option('Yes, a print', 'true'), new Option('No, not a print', 'false'));
    input.value = record.is_print === null ? '' : String(record.is_print); label.append(input); $('editFields').append(label);
  }
  $('editDialog').showModal();
}
$('editForm').onsubmit = async event => {
  event.preventDefault(); feedback(); const fields = Object.fromEntries(new FormData($('editForm')));
  if ('position' in fields) fields.position = fields.position === '' ? null : Number(fields.position);
  if ('is_print' in fields) fields.is_print = fields.is_print === '' ? null : fields.is_print === 'true';
  for (const key of Object.keys(fields)) if (fields[key] === editOriginal[key]) delete fields[key];
  if (!Object.keys(fields).length) { $('editDialog').close(); return; }
  $('saveEdit').disabled = true;
  try { if (await edit('correct', {record_id: editingId, fields}, editRevision)) $('editDialog').close(); else editRevision = state.revision; } finally { $('saveEdit').disabled = false; }
};
$('cancelEdit').onclick = () => $('editDialog').close();
$('measurementForm').onsubmit = async event => {
  event.preventDefault(); if (!state) return;
  const description = $('anchorDescription').value.trim(), width = $('anchorWidth').value,
    height = $('anchorHeight').value, dimensionSource = $('anchorSource').value.trim();
  let anchor = null;
  if (description || width || height || dimensionSource) {
    if (!selectedFrame || !description || !width || !height || !dimensionSource) {
      feedback('For an anchor, select its saved frame and provide both known board dimensions, description and source. Otherwise leave all anchor inputs empty.'); return;
    }
    anchor = {frame_ref: selectedFrame, description, width_m: width, height_m: height, dimension_source: dimensionSource};
  }
  $('assessMeasurement').disabled = true;
  try {
    const result = await api(endpoint('/measurement-assessment'), {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({
      expected_revision: state.revision, anchor, room_shape: $('roomShape').value, wall_coverage: $('wallCoverage').value,
      wall_frame_refs: [...$('measurementFrames').selectedOptions].map(o => o.value)})});
    render(result.state);
  } catch (error) { feedback(error.message); await refresh(); }
  finally { $('assessMeasurement').disabled = false; }
};
$('pricingForm').onsubmit = async event => {
  event.preventDefault();
  if (!state) return;
  if (liveReady) { feedback('Stop voice before running pricing, so new observations do not invalidate the results.'); return; }
  const secondCountry = $('secondCountry').value.trim();
  if ((secondCountry || $('secondCurrency').value || comparisonBooks.size) && comparisonBooks.size !== 10) { feedback('Select exactly 10 books for comparison, or clear all comparison selections and second-country fields.'); return; }
  $('priceRun').disabled = true; $('pricingStatus').textContent = 'Retrieving offers. This can take several minutes; avoid editing inventory until finished.';
  const body = {expected_revision: state.revision, country: $('priceCountry').value.trim(), currency: $('priceCurrency').value.trim(),
    second_country: secondCountry, second_currency: $('secondCurrency').value.trim(), comparison_book_ids: [...comparisonBooks],
    item_comparables: itemComparables, appraisal_threshold: $('appraisalThreshold').value || null};
  try {
    const result = await api(endpoint('/pricing'), {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    render(result.state); $('pricingStatus').textContent = 'Pricing checks saved. See values, source links and review queue. Missing values remain unknown.';
  } catch (error) { $('pricingStatus').textContent = error.message; await refresh(); }
  finally { $('priceRun').disabled = false; }
};
$('observe').onsubmit = async event => {
  event.preventDefault(); feedback(); const book = $('kind').value === 'book';
  const fields = book ? {title: $('name').value.trim(), shelf: $('location').value.trim()} : {description: $('name').value.trim(), category: $('location').value.trim()};
  if (!Object.values(fields).some(Boolean)) { feedback('Enter an actual observation or user statement first.'); return; }
  $('add').disabled = true;
  try { if (await edit('observe', {kind: book ? 'book' : 'item', fields, basis: $('basis').value, frame_ref: selectedFrame, note: 'User-entered provisional observation'})) { $('name').value = ''; $('location').value = ''; } } finally { $('add').disabled = false; }
};
$('talk').onsubmit = event => { event.preventDefault(); const text = $('message').value.trim(); if (text && send({type: 'text', text})) $('message').value = ''; };
$('start').onclick = startVoice; $('stop').onclick = stopVoice; $('camera').onclick = toggleCamera; $('snapshot').onclick = () => saveFrame();
$('beginDemo').onclick = async () => { $('beginDemo').disabled=true; try { await createSweep(true); } catch(error) {feedback(error.message);} finally {$('beginDemo').disabled=false;} };
$('finishDemo').onclick = async () => {
  $('finishDemo').disabled=true;
  try {
    await stopVoice();stopCamera();
    const result=await api(endpoint('/demo-finish'),{method:'POST'});render(result.state);
    $('demoStatus').textContent=`Small live demo frozen: ${result.demo.elapsed_seconds}s, ${result.demo.observed_book_candidates} book candidates, ${result.demo.saved_frame_count} frames. Keep the external recording unedited.`;
    $('demoExport').href=endpoint('/demo-export');$('demoExport').hidden=false;
  } catch(error) {feedback(error.message);$('finishDemo').disabled=false;}
};
$('new').onclick = async () => { if (confirm('Start a new sweep? This sweep stays saved locally. Export it first if needed.')) try { await createSweep(); } catch (error) { feedback(error.message); } };
window.addEventListener('pagehide', () => { stopCamera(); void stopVoice(); });
async function initialize() {
  try {
    const config = await api('/api/config');
    credentialsAvailable = config.has_api_key;
    $('credentials').textContent = config.has_api_key ? 'Live credentials are configured on the server.' : 'Voice unavailable until GOOGLE_API_KEY is set in the server environment. Manual capture and editing are available.';
    const saved = localStorage.getItem('librarySweepId');
    if (saved) { try { render(await api(`/api/sweeps/${saved}`)); } catch { await createSweep(); } } else await createSweep();
    $('start').disabled = !config.has_api_key; $('camera').disabled = false; $('add').disabled = false; $('new').disabled = false;
    status('Workspace ready. Saved inventory resumes after reload.');
    pollTimer = setInterval(() => { if (state && !liveReady && !$('editDialog').open) void refresh().catch(() => {}); }, 4000);
  } catch (error) { feedback(error.message); status('Could not open the workspace. Check the local server.'); }
}
setupAnnotations({getState:()=>state,getFrame:()=>selectedFrame,isCapturing:()=>liveReady||Boolean(camera),api,endpoint,render,feedback});
void initialize();
