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

test('DuckDuckGo consent shows free search and request limits before clicking',async()=>{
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
  assert.match(document.body.textContent!,/DuckDuckGo/);
  assert.match(document.body.textContent!,/Free/);
  assert.match(document.body.textContent!,/50 campaign searches/);
  assert.doesNotMatch(document.body.textContent!,/Uses up to 2 credits/);
  assert.equal(document.querySelector('button')?.disabled,false);
  await act(async()=>root.unmount());dom.window.close();
});
