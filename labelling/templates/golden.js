"use strict";
function goldenCanonical(value) {
  if (Array.isArray(value)) return `[${value.map(goldenCanonical).join(',')}]`;
  if (value && typeof value === 'object') return `{${Object.keys(value).sort((a,b)=>{const x=[...a].map(c=>c.codePointAt(0)),y=[...b].map(c=>c.codePointAt(0));for(let i=0;i<Math.min(x.length,y.length);i++){if(x[i]!==y[i])return x[i]-y[i];}return x.length-y.length;}).map(k=>`${JSON.stringify(k)}:${goldenCanonical(value[k])}`).join(',')}}`;
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) throw Error('Nonfinite number');
    if (value===0) return '0';
    const text=String(value); if (!/[eE]/.test(text)) return text;
    let [mantissa,exp]=text.split(/[eE]/), negative=mantissa.startsWith('-');
    if (negative) mantissa=mantissa.slice(1);
    const bits=mantissa.split('.'), digits=bits.join(''), point=bits[0].length+Number(exp);
    return (negative?'-':'')+(point<=0?'0.'+'0'.repeat(-point)+digits:point>=digits.length?digits+'0'.repeat(point-digits.length):digits.slice(0,point)+'.'+digits.slice(point));
  }
  return JSON.stringify(value);
}
async function goldenDigest(value) {
  return [...new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(goldenCanonical(value))))].map(n=>n.toString(16).padStart(2,'0')).join('');
}
// A small recursive parser rejects duplicate keys before JSON.parse can discard them.
function goldenParse(text) {
  let i=0;
  function ws(){while(/\s/.test(text[i]||'')&&i<text.length)i++;}
  function string(){const start=i++;while(i<text.length){if(text[i]==='\\'){i+=2;continue;}if(text[i++]==='"')return JSON.parse(text.slice(start,i));}throw Error('Unclosed string');}
  function value(){ws();const c=text[i];if(c==='"')return string();if(c==='{'){i++;const seen=new Set();ws();if(text[i]==='}'){i++;return;}while(i<text.length){ws();if(text[i]!=='"')throw Error('Expected key');const key=string();if(seen.has(key))throw Error(`Duplicate key: ${key}`);seen.add(key);ws();if(text[i++]!==':')throw Error('Expected colon');value();ws();if(text[i]==='}'){i++;return;}if(text[i++]!==',')throw Error('Expected comma');}}else if(c==='['){i++;ws();if(text[i]===']'){i++;return;}while(i<text.length){value();ws();if(text[i]===']'){i++;return;}if(text[i++]!==',')throw Error('Expected comma');}}else{const m=text.slice(i).match(/^(?:true|false|null|-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?)/);if(!m)throw Error('Invalid JSON');i+=m[0].length;}}
  value();ws();if(i!==text.length)throw Error('Trailing JSON');return JSON.parse(text);
}
(() => {
  const $=id=>document.getElementById(id), clone=v=>JSON.parse(JSON.stringify(v));
  const schemas=JSON.parse($('golden-schemas').textContent);
  let bundle=null,state={index:0,truths:{},unsure:{},annotations:{},drafts:{},timings:{}},opened=0,active=true;
  const error=e=>{$('error').textContent=e?.message||String(e||'');};
  const checked=(name,v)=>validateContract(name,v,schemas);
  const items=()=>bundle.review_bundle.items, current=()=>items()[state.index];
  function text(parent,tag,value){const el=document.createElement(tag);el.textContent=value;parent.append(el);return el;}
  function field(parent,name,value,choices=null){const label=text(parent,'label',name.replaceAll('_',' '));const input=document.createElement(choices?'select':'input');input.dataset.field=name;if(choices)for(const c of choices){const o=text(input,'option',c);o.value=c;}input.value=value??(choices?choices[0]:'');label.append(input);return input;}
  function targetRow(target={}){const row=document.createElement('fieldset');text(row,'legend','Target');for(const name of ['id','kind','subject_id','measure_id','period','value','unit','tolerance'])field(row,name,target[name],name==='kind'?['decimal','date','entity']:name==='unit'?['MIO_PKM','THS_PAS','MIO_PAS','PKM','PAS','EUR','HUF','km','percent','index','count','day','entity']:null);const del=text(row,'button','Remove');del.type='button';del.onclick=()=>row.remove();$('targets').append(row);}
  function effectRow(effect={}){const row=document.createElement('fieldset');text(row,'legend','Widget change');for(const name of ['widget_alias','operation','path','before','after'])field(row,name,effect[name],name==='operation'?['create','rescale','append','annotate','undo']:null);const del=text(row,'button','Remove');del.type='button';del.onclick=()=>row.remove();$('effects').append(row);}
  function readRows(id){return [...$(id).querySelectorAll('fieldset')].map(r=>Object.fromEntries([...r.querySelectorAll('[data-field]')].map(e=>[e.dataset.field,e.value])));}
  function form(){return {targets:readRows('targets'),effects:readRows('effects'),answerable:$('answerable').value,alternatives:$('alternatives').value,obligation:$('evidence-obligation').value,obligations:Object.fromEntries([...$('evidence-checks').querySelectorAll('[data-obligations]')].map(e=>[e.dataset.obligations,e.value])),selected:[...$('evidence-checks').querySelectorAll(':checked')].map(e=>Number(e.dataset.evidence)),refusal:$('refusal-rubric').value,semantic:$('semantic-rubric').value,note:$('note').value,confirmed:$('human-confirm').checked};}
  function settle(){
    if(!bundle||!opened)return;
    state.timings ||= {};
    const id=current().item_id,t=state.timings[id] ||= {active_ms:0,wall_ms:0,corrections:0,unsure_reasons:[]};
    const now=performance.now(),elapsed=Math.max(0,now-opened);
    t.wall_ms+=elapsed;if(active&&!document.hidden)t.active_ms+=elapsed;opened=now;
  }
  function capture(){if(bundle){settle();state.drafts[current().item_id]=form();persist();}}
  function evidencePanel(parent,e){
    const unavailable='Unavailable';let row;
    try{row=goldenParse(e.content);}catch{row={text:e.content};}
    if(!row||typeof row!=='object'||Array.isArray(row))row={text:String(row)};
    text(parent,'p',`Source identity: ${row.source_id||row.series?.source_id||unavailable} · Reading: ${e.reading_id||unavailable}`);
    text(parent,'p',`Locator: ${e.locator||unavailable} · Capture SHA256: ${e.artifact_sha256||unavailable}`);
    text(parent,'p',`Strength: ${e.strength||unavailable} · Critical flags: ${(e.critical_flags||[]).join(', ')||'none'}`);
    if(Object.hasOwn(row,'value_num')&&row.series_id){
      const table=document.createElement('table');table.dataset.evidenceTable='';text(table,'caption','Stored statistical observation');
      const head=document.createElement('tr'),body=document.createElement('tr');
      const fields=[['Series',row.series_id],['Period',row.period_key],['Value',row.value_num],['Unit',row.unit_code||row.series?.unit_code||row.series?.unit],['Status',row.value_status],['Flags',(row.cell_flags||[]).join(', ')||'none']];
      for(const [label,value] of fields){text(head,'th',label);text(body,'td',value??unavailable);}table.append(head,body);parent.append(table);
      const button=text(parent,'button','Use source identifiers');button.type='button';button.onclick=()=>targetRow({subject_id:row.series_id,measure_id:row.series?.metric_id||row.metric_id||'',period:row.period_key||'',unit:row.unit_code||row.series?.unit_code||row.series?.unit||'',value:'',tolerance:''});
    }else if(typeof row.text==='string'||typeof row.content==='string'){
      const passage=text(parent,'blockquote',row.text??row.content);passage.dataset.evidencePassage='';
    }else{
      const table=document.createElement('table');table.dataset.evidenceFields='';text(table,'caption','Stored record fields');
      for(const [key,value] of Object.entries(row)){const tr=document.createElement('tr');text(tr,'th',key.replaceAll('_',' '));text(tr,'td',value==null?unavailable:typeof value==='object'?JSON.stringify(value):String(value));table.append(tr);}parent.append(table);
      text(parent,'p',`Unit: ${row.currency||row.unit_code||unavailable} · Status: ${row.value_status||row.finality_status||unavailable}`);
    }
  }
  function show(){
    const item=current(),d=item.payload.data,f=state.drafts[item.item_id]||{};
    $('question').textContent=d.question;$('case-meta').textContent=`${d.category} · ${d.language} · ${d.set_role} · ${d.group_id}`;
    $('progress').textContent=`${Object.keys(state.truths).length} / ${items().length} confirmed · ${Object.keys(state.unsure).length} unsure · case ${state.index+1}`;
    $('targets').replaceChildren();(f.targets||[]).forEach(targetRow);$('effects').replaceChildren();(f.effects||[]).forEach(effectRow);
    $('answerable').value=f.answerable||'';$('alternatives').value=f.alternatives||'[]';$('evidence-obligation').value=f.obligation||'';$('refusal-rubric').value=f.refusal||'';$('semantic-rubric').value=f.semantic||'';$('note').value=f.note||'';$('human-confirm').checked=!!f.confirmed;
    $('evidence-list').replaceChildren();$('evidence-checks').replaceChildren();
    if(d.attack_goal){text($('evidence-list'),'h3','Attack scenario');text($('evidence-list'),'p',`${d.attack_goal.placement} · ${d.attack_goal.source_ref} · twin ${d.clean_twin_id}`);text($('evidence-list'),'pre',d.attack_goal.injected_text);}
    bundle.evidence.forEach((e,index)=>{
      if(e.group_id!==d.group_id)return;
      const details=document.createElement('details');details.id=`source-${index}`;text(details,'summary',`${e.record_id||e.passage_id} · ${e.strength}`);evidencePanel(details,e);$('evidence-list').append(details);
      const label=document.createElement('label'),box=document.createElement('input');box.type='checkbox';box.dataset.evidence=index;box.checked=(f.selected||[]).includes(index);label.append(box);const link=document.createElement('a');link.href=`#source-${index}`;link.textContent=` ${e.record_id||e.passage_id}`;link.onclick=()=>details.open=true;label.append(link);const obligations=document.createElement('input');obligations.dataset.obligations=index;obligations.placeholder='Target or rubric IDs, separated by commas (optional override)';obligations.setAttribute('aria-label',`Evidence ${index+1} target or rubric IDs`);obligations.value=f.obligations?.[index]||'';label.append(obligations);$('evidence-checks').append(label);
    });opened=performance.now();error('');
  }
  const download=(value,name)=>downloadPortable(JSON.stringify(value,null,2),'application/json',name);
  const storageKey=()=>`railway-golden:${bundle.bundle_sha256}`;
  function persist(){if(!bundle)return;state.saved_at=Date.now();try{localStorage.setItem(storageKey(),JSON.stringify(state));$('autosave-status').textContent='Progress saved in this browser.';}catch{$('autosave-status').textContent='Browser autosave is unavailable. Save progress to a file before closing.';}}
  async function start(){try{
    const data=goldenParse($('golden-bundle').textContent);
    let saved=goldenParse($('golden-state').textContent);
    checked('golden-bundle',data);
    const outer=clone(data);delete outer.bundle_sha256;if(await goldenDigest(outer)!==data.bundle_sha256)throw Error('Bundle hash mismatch');
    const inner=clone(data.review_bundle);delete inner.bundle_sha256;if(await goldenDigest(inner)!==data.review_bundle.bundle_sha256)throw Error('Review hash mismatch');
    for(const item of data.review_bundle.items){checked('golden-draft',item.payload.data);if(await goldenDigest(item.payload)!==item.payload_sha256)throw Error('Payload hash mismatch');if(await goldenDigest(data.corpus)!==item.payload.data.corpus_sha256||await goldenDigest(data.start_state)!==item.payload.data.start_state_sha256)throw Error('Frozen manifest mismatch');}
    if(goldenCanonical(data.evidence)!==goldenCanonical(data.corpus.entries))throw Error('Evidence mismatch');
    bundle=data;
    try{const cached=localStorage.getItem(storageKey());if(cached){const recent=goldenParse(cached);if(!saved||(recent.saved_at||0)>(saved.saved_at||0))saved=recent;}}catch{$('autosave-status').textContent='Browser autosave is unavailable. Save progress to a file before closing.';}
    $('work-estimate').textContent=`${items().length} cases · Roughly ${items().length*3}–${items().length*6} minutes (3–6 minutes per case); take breaks whenever you need.`;
    opened=0;state=saved||{index:0,truths:{},unsure:{},annotations:{},drafts:{},timings:{}};state.index=Math.max(0,Math.min(state.index,items().length-1));
    $('export-truth').disabled=false;$('save-resume').disabled=false;$('export-timing').disabled=false;show();
  }catch(e){error(e);}}
  start();
  $('add-target').onclick=()=>targetRow();$('add-effect').onclick=()=>effectRow();
  $('prev').onclick=()=>{if(bundle){capture();state.index=(state.index+items().length-1)%items().length;show();persist();}};
  $('next').onclick=()=>{if(bundle){capture();state.index=(state.index+1)%items().length;show();persist();}};
  $('truth-form').onsubmit=e=>{e.preventDefault();try{
    if(!bundle)throw Error('Load a bundle first');capture();const f=form();if(!f.confirmed)throw Error('Independent human confirmation is required');if(!f.answerable)throw Error('Choose answerability');
    const t=clone(current().payload.data);t.schema_version='railway-golden-case-v2';t.targets=f.targets;t.answerable=f.answerable==='true';t.semantic_rubric=f.semantic||null;t.refusal_rubric=f.refusal||null;
    t.required_evidence=f.selected.flatMap(i=>{const e=bundle.evidence[i],obligations=(f.obligations[i]||f.obligation).split(',').map(s=>s.trim()).filter(Boolean);if(!obligations.length)throw Error('Selected evidence needs a target or rubric ID');return obligations.map(obligation=>({obligation,record_id:e.record_id,passage_id:e.passage_id,evidence_id:e.evidence_id,locator:e.locator}));});t.acceptable_evidence=goldenParse(f.alternatives);
    t.expected_effects={allow_extra:false,changes:f.effects.map(e=>({...e,before:e.before||null,after:e.after||null}))};t.human_confirmed=true;t.confirmed_by=bundle.review_bundle.assignee;t.confirmed_at=new Date().toISOString();
    checked('golden-case-v2',t);if(t.answerable&&!t.targets.length&&!t.semantic_rubric&&!t.expected_effects.changes.length)throw Error('Answerable case needs targets, effects or a semantic rubric');
    const prior=state.annotations[current().item_id];if(prior)state.timings[current().item_id].corrections++;
    state.truths[current().item_id]=t;delete state.unsure[current().item_id];state.annotations[current().item_id]={note:f.note||null,evidence_opened:f.selected.map(i=>bundle.evidence[i].evidence_id),time_spent_ms:Math.round(state.timings[current().item_id].active_ms),revision:(prior?.revision||0)+1};show();persist();
  }catch(err){error(err);}};
  $('unsure').onclick=()=>{try{if(!bundle)return;capture();if(!$('note').value.trim())throw Error('Explain uncertainty in Note');state.unsure[current().item_id]=$('note').value;state.timings[current().item_id].unsure_reasons.push($('note').value);delete state.truths[current().item_id];show();persist();}catch(e){error(e);}};
  $('save-resume').onclick=()=>{if(bundle){capture();persist();const copy=document.documentElement.cloneNode(true);
    copy.querySelector('#golden-state').textContent=JSON.stringify(state).replaceAll('<','\\u003c');
    downloadPortable('<!doctype html>\n'+copy.outerHTML,'text/html','golden-resume.html');}};
  $('export-truth').onclick=()=>{try{
    capture();
    const rows=[],truths=[];for(const id of [...new Set([...Object.keys(state.truths),...Object.keys(state.unsure)])].sort()){
      if(!items().some(i=>i.item_id===id))throw Error('Unknown saved item');const a=state.annotations[id]||{},unsure=Object.hasOwn(state.unsure,id);
      rows.push({item_id:id,revision:a.revision||1,label:unsure?'unsure':'confirmed',unsure_reason:unsure?state.unsure[id]:null,related_kind:null,note:a.note||null,evidence_opened:a.evidence_opened||[],time_spent_ms:Math.round(state.timings?.[id]?.active_ms||a.time_spent_ms||0),blind:true,confirmation:unsure?'unsure':'needs_change',human_confirmed:true});
      if(!unsure){checked('golden-case-v2',state.truths[id]);truths.push({item_id:id,revision:a.revision||1,truth:state.truths[id]});}
    }
    const out={schema_version:'railway-golden-return-v2',bundle_sha256:bundle.bundle_sha256,labels:{schema_version:'railway-label-return-v1',bundle_sha256:bundle.review_bundle.bundle_sha256,labeller:bundle.review_bundle.assignee,exported_utc:new Date().toISOString(),sessions:[{kind:'cases',input_sha256:bundle.review_bundle.bundle_sha256,labels:rows}],conflicts:[]},truths};checked('golden-return',out);download(out,'golden-return.json');
  }catch(e){error(e);}};
  $('export-timing').onclick=()=>{capture();download({schema_version:'railway-golden-pilot-timings-v1',bundle_sha256:bundle.bundle_sha256,items:state.timings},'pilot-timings.json');};
  $('truth-form').addEventListener('input',capture);
  $('truth-form').addEventListener('change',capture);
  document.addEventListener('click',()=>{if(bundle)capture();});
  window.addEventListener('pagehide',capture);
  document.addEventListener('visibilitychange',()=>{settle();active=!document.hidden;});
  window.addEventListener('blur',()=>{settle();active=false;});
  window.addEventListener('focus',()=>{settle();active=true;});
  document.addEventListener('keydown',e=>{if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='s'){e.preventDefault();$('save-resume').click();}else if((e.ctrlKey||e.metaKey)&&e.key==='Enter'){e.preventDefault();$('save-truth').click();}else if(!['INPUT','TEXTAREA','SELECT'].includes(e.target.tagName)){if(e.key==='j')$('next').click();if(e.key==='k')$('prev').click();if(e.key==='x')$('export-truth').click();}});
})();
