"""PageGold controller embedded in LA's shared golden shell."""

SCRIPT = r"""/* PageGold adapter for the shared golden shell. No alternative visual theme. */
"use strict";
(async () => {
  const $ = id => document.getElementById(id), clone = v => JSON.parse(JSON.stringify(v));
  const config = JSON.parse($('golden-context').textContent), bundle = JSON.parse($('golden-bundle').textContent);
  const schemas = JSON.parse($('golden-schemas').textContent), items = bundle.items;
  const key = `railway-page-gold:${bundle.bundle_sha256}`;
  let state = {index: 0, drafts: {}, saved: {}, timings: {}}, started = performance.now();
  const restored = JSON.parse($('golden-state').textContent);
  try { state = restored || JSON.parse(localStorage.getItem(key)) || state; } catch {}
  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [k,v] of Object.entries(attrs)) {
      if (k === 'text') node.textContent = v;
      else if (k.startsWith('on')) node[k] = v;
      else node.setAttribute(k, v);
    }
    node.append(...children.filter(c => c !== null)); return node;
  }
  const current = () => items[state.index];
  function draft() { const item = current(); return state.drafts[item.item_id] ||= {page:clone(item.payload.data), note:'', disposition:'confirmed'}; }
  function persist() {
    try { localStorage.setItem(key, JSON.stringify(state)); $('autosave-status').textContent = 'Progress saved in this browser.'; }
    catch { $('autosave-status').textContent = 'Autosave unavailable. Download your labels before closing.'; }
  }
  function record() {
    const p=draft().page;
    $('recorded').textContent = `What will be recorded: ${p.regions.length} source regions, ${p.cells.length} cells, reading order, your notes and elapsed labelling time. ${draft().disposition==='unsure'?'This page stays unsure.':'Confirmation requires Save this page.'}`;
  }
  function input(label, value, change, multiline=false) {
    const field=el(multiline?'textarea':'input', {'aria-label':label}); field.value=value;
    if(multiline)field.rows=4;
    field.oninput=()=>{change(field.value);persist();record();};
    return el('label',{class:'notes'},el('span',{text:label}),field);
  }
  function editor() {
    const d=draft(), p=d.page, target=$('answer-steps'); target.replaceChildren();
    const choices=el('div',{class:'options',role:'radiogroup','aria-label':'Page decision'});
    for(const [value,title] of [['confirmed','I can annotate this page'],['unsure','I need help with this page']]) {
      choices.append(el('button',{type:'button',class:'option',role:'radio','aria-checked':String(d.disposition===value),onclick:()=>{d.disposition=value;persist();editor();record();}},el('b',{text:title})));
    }
    target.append(choices,el('p',{class:'explain',text:'Draw a box on the source to add a text region. Enter the source words and block kind below. Add all table cells, including headers. Values and years must come from the source.'}));
    for(const [i,r] of p.regions.entries()) {
      const card=el('div',{class:'card'});
      card.append(input(`Region ${i+1} source text`,r.text,v=>r.text=v,true));
      const kind=el('select',{'aria-label':`Region ${i+1} block kind`});
      for(const k of ['paragraph','heading','caption','table','figure','list_item','footnote']) kind.append(el('option',{value:k,text:k}));
      kind.value=r.block_kind||r.kind;kind.onchange=()=>{r.block_kind=kind.value;persist();};
      card.append(kind,el('button',{type:'button',text:'Remove region',onclick:()=>{p.regions.splice(i,1);p.reading_order=p.reading_order.filter(id=>id!==r.id);persist();editor();}}));target.append(card);
    }
    target.append(input('Reading order (region IDs separated by commas)',p.reading_order.join(', '),v=>p.reading_order=v.split(',').map(s=>s.trim()).filter(Boolean)));
    target.append(el('button',{type:'button',text:'Add table cell',onclick:()=>{p.cells.push({table_id:'table-1',r:0,c:0,bbox_norm:[0,0,1,1],text:'',value_num:null,unit:null,row_header:[],col_header:[],year:null,year_required:true});persist();editor();record();}}));
    for(const [i,c] of p.cells.entries()) {
      const card=el('div',{class:'card'});
      for(const [field,label] of [['table_id','Table ID'],['r','Row'],['c','Column'],['text','Source cell text'],['value_num','Exact numeric value (blank for text)'],['unit','Unit'],['year','Applicable year']]) {
        card.append(input(`Cell ${i+1} ${label}`,c[field]??'',v=>c[field]=['r','c','year'].includes(field)?(v===''?null:Number(v)):v||null));
      }
      for(const field of ['row_header','col_header'])card.append(input(`Cell ${i+1} ${field}`,c[field].join(' | '),v=>c[field]=v.split('|').map(s=>s.trim()).filter(Boolean)));
      card.append(input(`Cell ${i+1} box x0,y0,x1,y1 (0 to 1)`,c.bbox_norm.join(','),v=>c.bbox_norm=v.split(',').map(Number)),el('button',{type:'button',text:'Remove cell',onclick:()=>{p.cells.splice(i,1);persist();editor();}}));target.append(card);
    }
    const advanced=el('details',{},el('summary',{text:'Edit the full page annotation (optional)'}));
    advanced.append(input('Page annotation JSON',JSON.stringify(p,null,2),v=>{try{const x=JSON.parse(v);validateContract('page-gold',x,schemas);d.page=x;$('error').textContent='';}catch(e){$('error').textContent=e.message;}},true));target.append(advanced);
  }
  function sources() {
    const item=current(), info=config.entries[item.item_id], image=new Image(); image.src=config.images[item.payload.data.image_sha_view];image.alt=`Source physical page ${item.payload.data.page_no}`;
    image.style.maxWidth='100%';image.draggable=false;
    const figure=el('div',{style:'position:relative'},image);
    for(const r of draft().page.regions){const b=r.bbox_norm;figure.append(el('div',{'aria-label':`Highlighted region ${r.id}`,style:`position:absolute;pointer-events:none;left:${b[0]*100}%;top:${b[1]*100}%;width:${(b[2]-b[0])*100}%;height:${(b[3]-b[1])*100}%;border:2px solid var(--unsure);background:color-mix(in srgb,var(--hit) 25%,transparent)`}));}
    const card=el('article',{class:'card ticked'},el('h3',{text:info.publisher}),el('p',{class:'meta',text:`${info.dataset_title} · captured ${info.captured_at}`}),el('a',{href:info.source_url,target:'_blank',rel:'noopener noreferrer',text:'Original source ↗'}),el('p',{class:'explain',text:'The entire shown page is the region to label. Drag over it to mark an exact excerpt.'}),figure);
    let origin=null;
    image.onpointerdown=e=>{const b=image.getBoundingClientRect();origin=[(e.clientX-b.left)/b.width,(e.clientY-b.top)/b.height];image.setPointerCapture(e.pointerId);};
    image.onpointerup=e=>{if(!origin)return;const b=image.getBoundingClientRect(),end=[(e.clientX-b.left)/b.width,(e.clientY-b.top)/b.height];const box=[Math.min(origin[0],end[0]),Math.min(origin[1],end[1]),Math.max(origin[0],end[0]),Math.max(origin[1],end[1])].map(v=>Math.max(0,Math.min(1,v)));origin=null;if(box[2]-box[0]<.005||box[3]-box[1]<.005)return;const p=draft().page,id=`region-${Date.now()}`;p.regions.push({id,kind:'text',block_kind:'paragraph',bbox_norm:box,text:''});p.reading_order.push(id);persist();sources();editor();record();};
    const marks=el('ol',{'aria-label':'Selected source regions'});
    for(const r of draft().page.regions)marks.append(el('li',{text:`${r.id}: ${r.bbox_norm.map(n=>n.toFixed(3)).join(', ')} ${r.text}`}));
    card.append(marks);$('evidence-list').replaceChildren(card);
  }
  function render() {
    const item=current(), info=config.entries[item.item_id];
    $('question').textContent=`What does ${info.slot} say, and in what reading order?`;
    $('summary').textContent=`Annotate the ${item.payload.data.language.toUpperCase()} ${item.payload.data.page_kind} page using its visible source.`;
    $('kind-explain').textContent='Copy words, numbers and dates exactly. Include the full unit, year and headers for each numeric cell. Use Mark unsure whenever the source is ambiguous.';
    $('case-position').textContent=`Page ${state.index+1} of ${items.length} · ${info.slot}`;
    $('question-lang').textContent=item.payload.data.language.toUpperCase();
    const nav=$('case-list');nav.replaceChildren();
    items.forEach((it,i)=>nav.append(el('button',{type:'button','data-case':i,'aria-current':String(i===state.index),text:`${state.saved[it.item_id]?'✓ ':''}${config.entries[it.item_id].slot}`,onclick:()=>{settle();state.index=i;persist();render();}})));
    $('note').value=draft().note;$('note').oninput=()=>{draft().note=$('note').value;persist();};
    $('progress').textContent=`${Object.keys(state.saved).length} of ${items.length} done`;
    $('progress-bar').style.width=`${100*Object.keys(state.saved).length/items.length}%`;
    $('save-truth').textContent='Save this page';$('case-status').textContent=state.saved[item.item_id]?'Saved':'';
    sources();editor();record();started=performance.now();
  }
  function settle(){const id=current().item_id;state.timings[id]=(state.timings[id]||0)+performance.now()-started;started=performance.now();}
  function save(unsure=false) {
    try{
      const item=current(),d=draft(),page=clone(d.page);unsure=unsure||d.disposition==='unsure';
      if(unsure&&!d.note.trim())throw Error('Write in Notes why this page is unsure.');
      for(const k of ['page_id','artifact_sha256','page_no','language','page_kind','image_sha_view'])if(page[k]!==item.payload.data[k])throw Error('The assigned page identity cannot change.');
      if(!unsure&&!page.regions.some(r=>r.text.trim()))throw Error('Annotate at least one visible text region, or mark unsure.');
      settle();page.revision=(state.saved[item.item_id]?.page.revision||item.revision-1)+1;
      page.human_confirmed=!unsure;page.confirmed_by=unsure?null:bundle.assignee;page.confirmed_at=unsure?null:new Date().toISOString();
      validateContract('page-gold',page,schemas);state.saved[item.item_id]={page,unsure,note:d.note,time_spent_ms:Math.round(state.timings[item.item_id])};persist();$('error').textContent='';render();
    }catch(e){$('error').textContent=e.message;}
  }
  function download(name,data,type='application/json') {const a=el('a',{download:name,href:URL.createObjectURL(new Blob([data],{type}))});a.click();URL.revokeObjectURL(a.href);}
  $('save-truth').onclick=()=>save();$('unsure').onclick=()=>save(true);
  $('prev').onclick=()=>{if(state.index>0){settle();state.index--;persist();render();}};
  $('next').onclick=()=>{if(state.index<items.length-1){settle();state.index++;persist();render();}};
  $('export-truth').onclick=async()=>{
    try{
      const labels=[],pages={};
      for(const item of items){const saved=state.saved[item.item_id];if(!saved)continue;pages[item.item_id]=saved.page;labels.push({item_id:item.item_id,revision:saved.page.revision,label:saved.unsure?'unsure':'confirmed',unsure_reason:saved.unsure?saved.note:null,related_kind:null,note:saved.note||null,evidence_opened:[],time_spent_ms:saved.time_spent_ms,blind:true,confirmation:saved.unsure?'unsure':'correct',human_confirmed:!saved.unsure,annotation_sha256:await goldenDigest(saved.page)});}
      if(!labels.length)throw Error('Save at least one page before downloading.');
      const returned={schema_version:'railway-label-return-v1',bundle_sha256:bundle.bundle_sha256,labeller:bundle.assignee,exported_utc:new Date().toISOString(),sessions:[{kind:'pages',input_sha256:bundle.bundle_sha256,labels}],conflicts:[]};
      validateContract('label-return',returned,schemas);download('page-labels.json',JSON.stringify({schema_version:'railway-page-export/1',labels:returned,pages},null,2));
    }catch(e){$('error').textContent=e.message;}
  };
  $('save-resume').onclick=()=>{persist();const copy=document.documentElement.cloneNode(true);copy.querySelector('#golden-state').textContent=JSON.stringify(state).replace(/</g,'\\u003c');download('page-progress.html','<!doctype html>'+copy.outerHTML,'text/html');};
  $('export-truth').disabled=false;$('save-resume').disabled=false;$('work-estimate').textContent='Label the ten source pages. The issuer records real delivery time; this page records your elapsed time.';
  document.querySelector('.lede').textContent='Read each source page and record its words, reading order and numeric cells. Your independent labels will be used to test two document readers.';
  document.querySelector('#how .how-body ol').replaceChildren(...['Read the question and summary.','Inspect the source card and draw regions on the page.','Enter source text, block kinds, reading order and all table cells.','Save this page, or add a note and Mark unsure.','Download my labels (JSON) and return that one file to the lead.'].map(text=>el('li',{text})));
  $('golden-title').textContent='Railway document pages';render();
})();
"""
