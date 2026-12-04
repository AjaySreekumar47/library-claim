const $=id=>document.getElementById(id),sid=new URLSearchParams(location.search).get('sweep');
let state;
async function request(path,options) {const r=await fetch(path,options);if(!r.ok)throw Error(r.status===409?'Stop voice, refresh this page, and retry against the current sweep.':'Check the ISBN, locale, record and provider configuration.');return r.json();}
function render() {
  $('testerLocale').textContent=`Saved locale: ${state.packet.sweep.country||'unconfirmed'} / ${state.packet.sweep.currency||'unconfirmed'}`;
  $('testerResults').replaceChildren();
  for(const check of state.packet.tester_price_checks||[]) {
    const card=document.createElement('article');
    const title=document.createElement('h2');title.textContent=`Manually verified ISBN ${check.isbn}`;card.append(title);
    for(const [label,cost] of [['New replacement',check.replacement_cost],['Used',check.used_value]]) {
      const p=document.createElement('p');p.textContent=`${label}: ${cost.amount??'unknown'} ${cost.currency||check.currency}`;card.append(p);
      for(const offer of cost.provenance||[]) {
        const a=document.createElement('a');a.textContent=`${offer.source_type}: ${offer.condition}, ${offer.amount} ${offer.currency}, ${offer.country}; retrieved ${offer.retrieved_at}`;
        if(/^https?:\/\//.test(offer.url)){a.href=offer.url;a.target='_blank';a.rel='noopener';}card.append(a,document.createElement('br'));
      }
    }
    const reason=document.createElement('p');reason.textContent=check.reason;card.append(reason);$('testerResults').append(card);
  }
}
async function load(){if(!sid)throw Error('Open this page using the separate tester link in the sweep workspace.');
  state=await request(`/api/sweeps/${encodeURIComponent(sid)}`);render();
  $('testerBook').replaceChildren(...state.packet.books.map(b=>new Option(`${b.title||'Unread title'} (${b.id.slice(0,8)})`,b.id)));
  const config=await request('/api/config');$('testerProvider').textContent=config.has_price_provider?'Provider token present; access and offers still require a real retrieval.':'eBay provider token absent. A check will record the blocker with blank prices; no offers can be retrieved.';
}
$('testerForm').onsubmit=async event=>{event.preventDefault();$('testerRun').disabled=true;$('testerStatus').textContent='Retrieving edition-matched new/used offers (25-second limit)…';
  try {state=await request(`/api/sweeps/${encodeURIComponent(sid)}`);
    const result=await request(`/api/sweeps/${encodeURIComponent(sid)}/tester-pricing`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({expected_revision:state.revision,record_id:$('testerBook').value,isbn:$('testerIsbn').value,manually_verified:$('testerVerified').checked})});
    state=result.state;render();$('testerStatus').textContent='Separate tester result saved. Return to the capture tab to export.';
  }catch(e){$('testerStatus').textContent=e.message;}finally{$('testerRun').disabled=false;}};
load().catch(e=>$('testerStatus').textContent=e.message);
