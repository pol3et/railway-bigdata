import test from 'node:test';
import assert from 'node:assert/strict';
import {existsSync} from 'node:fs';
import React,{act} from 'react';
import {JSDOM} from 'jsdom';
import {createRoot} from 'react-dom/client';

test('web leads spend only on click; reopen reads; Keep stays pending and source text is inert',async()=>{
  assert.ok(existsSync(new URL('../conversation/cards/WebSearch.tsx',import.meta.url)),'web leads panel missing');
  const {WebSearch}=await import('../conversation/cards/WebSearch');
  const dom=new JSDOM('<div id="root"></div>',{url:'http://localhost'});
  Object.assign(globalThis,{window:dom.window,document:dom.window.document,IS_REACT_ACT_ENVIRONMENT:true});
  let calls=0,keeps=0;
  const receipt:any={attempt_id:'attempt',status:'ok',error:null,usage:{reported_credits:2,usage_known:true,reserved_credits:2},leads:[
    {lead_id:'lead',title:'<img src=x onerror=alert(1)>',publisher:'example.org',url:'https://example.org/rail',snippet:'Untrusted lead text',published_at:null,date_basis:'unknown'}]};
  const view:any={offer:{offer_version:1},attempts:[],keeps:[],budget:{session_remaining:3,campaign_remaining:50},availability:'available'};
  const actions={onReadWebSearch:async()=>view,onWebSearch:async()=>{calls++;view.attempts=[receipt];return receipt;},
    onKeepLead:async()=>{keeps++;return {keep_id:'keep',state:'pending_capture' as const,fetch_request_id:null,error:null};}};
  const root=createRoot(document.getElementById('root')!);
  const render=async()=>{await act(async()=>root.render(<React.StrictMode><WebSearch reportId="report" offerId="offer" {...actions}/></React.StrictMode>));};
  await render();assert.equal(calls,0);
  let button=[...document.querySelectorAll('button')].find(b=>b.textContent==='Search the web')!;
  await act(async()=>button.click());assert.equal(calls,1);
  assert.match(document.body.textContent!,/Live web leads/);assert.match(document.body.textContent!,/Date unknown/);
  assert.equal(document.querySelectorAll('img').length,0);assert.equal(document.querySelector('a')?.rel,'noopener noreferrer');
  button=[...document.querySelectorAll('button')].find(b=>b.textContent==='Keep')!;
  await act(async()=>button.click());assert.equal(keeps,1);assert.match(document.body.textContent!,/Saved reference; capture pending/);
  await act(async()=>root.render(<div/>));await render();assert.equal(calls,1);
  assert.equal([...document.querySelectorAll('button')].filter(b=>b.textContent==='Search the web').length,0);
  await act(async()=>root.unmount());dom.window.close();
});

test('P6 available search omits spend and budget wording before clicking',async()=>{
  const {WebSearch}=await import('../conversation/cards/WebSearch');
  const dom=new JSDOM('<div id="root"></div>',{url:'http://localhost'});
  Object.assign(globalThis,{window:dom.window,document:dom.window.document,IS_REACT_ACT_ENVIRONMENT:true});
  let calls=0;
  const view:any={offer:{offer_version:1},attempts:[],keeps:[],availability:'available',budget:{
    provider:'duckduckgo',call_credits:0,session_remaining:3,campaign_remaining:0,campaign_searches_remaining:50,reserved_credits:0}};
  const root=createRoot(document.getElementById('root')!);
  await act(async()=>root.render(<WebSearch reportId="report" offerId="offer" onReadWebSearch={async()=>view}
    onWebSearch={async()=>{calls++;return {} as any;}}/>));
  assert.equal(calls,0);
  assert.doesNotMatch(document.body.textContent!,/credits|searches left|campaign|Free/i);
  assert.equal(document.querySelector('button')?.disabled,false);
  await act(async()=>root.unmount());dom.window.close();
});

test('P6 web cards have a title, domain fallback, date, snippet and named external chip; spend only on refusal',async()=>{
 const {WebSearch}=await import('../conversation/cards/WebSearch');const dom=new JSDOM('<div id="root"></div>');
 Object.assign(globalThis,{window:dom.window,document:dom.window.document,IS_REACT_ACT_ENVIRONMENT:true});
 const root=createRoot(document.getElementById('root')!);
 const receipt:any={status:'ok',usage:{usage_known:true,reported_credits:2},leads:[{lead_id:'l',title:'Rail service expands',publisher:null,url:'https://example.org/news',published_at:'2026-11-16',snippet:'More trains serve the region.'}]};
 const view:any={availability:'available',offer:{offer_version:1},attempts:[receipt],keeps:[]};
 try{await act(async()=>root.render(<WebSearch reportId="r" offerId="o" onReadWebSearch={async()=>view}/>));
 const card=document.querySelector('article.web-result');assert.ok(card);assert.equal(card.querySelector('h5')?.textContent,'Rail service expands');
 assert.match(card.textContent!,/example.org/);assert.match(card.textContent!,/16 Nov 2026/);
 assert.equal(card.querySelector('.web-result-snippet')?.textContent,'More trains serve the region.');
 assert.match(card.querySelector('a.external-chip')?.getAttribute('aria-label')??'',/At publisher.*Rail service expands/);
 assert.doesNotMatch(document.body.textContent!,/https?:\/\/|credits used|reserved/i);
 await act(async()=>root.render(<WebSearch key="refusal" reportId="r" offerId="o" onReadWebSearch={async()=>({...view,availability:'budget_reached',attempts:[]})}/>));
 assert.match(document.body.textContent!,/Web search limit reached for this report/);
 }finally{await act(async()=>root.unmount());dom.window.close();}
});

test('P6 timeout and cancellation receipts omit provider charge wording',async()=>{
 const {WebSearch}=await import('../conversation/cards/WebSearch');const dom=new JSDOM('<div id="root"></div>');
 Object.assign(globalThis,{window:dom.window,document:dom.window.document,IS_REACT_ACT_ENVIRONMENT:true});const root=createRoot(document.getElementById('root')!);
 try{for(const status of ['timeout','cancelled']){
  const receipt:any={status,error:{code:status==='timeout'?'TIMEOUT':'CANCELLED',message:'Search stopped; its charge may still apply.'},usage:{usage_known:false,reserved_credits:2},leads:[]};
  await act(async()=>root.render(<WebSearch key={status} reportId="r" offerId="o" onReadWebSearch={async()=>({availability:'available',offer:{offer_version:1},attempts:[receipt],keeps:[]} as any)}/>));
  assert.doesNotMatch(document.body.textContent!,/charge|credits|reserved/i);
  assert.match(document.body.textContent!,status==='timeout'?/timed out/i:/cancelled/i);
 }}finally{await act(async()=>root.unmount());dom.window.close();}
});
