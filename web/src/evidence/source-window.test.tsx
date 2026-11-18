import test from 'node:test';
import assert from 'node:assert/strict';
import React, {act} from 'react';
import {createRoot} from 'react-dom/client';
import {JSDOM} from 'jsdom';
import {SourceWindow, type SourceTarget, type SourceWindowResponse} from './SourceWindow';
import {EvidencePanel as Inspector} from './EvidencePanel';
import {createServices} from '../stream/services';

const target:SourceTarget={run_id:'00000000-0000-4000-8000-000000000001',evidence_id:'00000000-0000-4000-8000-000000000002',edition_id:'00000000-0000-4000-8000-000000000003',reading_id:'00000000-0000-4000-8000-000000000004',fetch_id:'00000000-0000-4000-8000-000000000005',artifact_sha:'a'.repeat(64)};
function response(t=target):SourceWindowResponse{return {schema_version:1,target:t,unavailable:null,window:{header:['geo','OBS_VALUE','OBS_FLAG'],rows:[['AT','7,710','p'],['HU',':','C']],focus:{r:0,c:1},source_hash:t.artifact_sha,flags_legend:{p:'Provisional',C:'Confidential'}}};}
function deferred<T>(){let resolve!:(v:T)=>void;let reject!:(e:unknown)=>void;const promise=new Promise<T>((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};}
function setup(){const dom=new JSDOM('<div id="root"></div>',{url:'http://localhost'});Object.assign(globalThis,{window:dom.window,document:dom.window.document,HTMLElement:dom.window.HTMLElement,IS_REACT_ACT_ENVIRONMENT:true});const node=document.getElementById('root')!;const root=createRoot(node);return {node,root,close:async()=>{await act(async()=>root.unmount());dom.window.close();}};}
async function click(node:Element,label:string){const button=Array.from(node.querySelectorAll('button')).find(b=>b.textContent===label);assert.ok(button,label);await act(async()=>button.click());}

test('open stored copy highlights exact cell, preserves flags, and Back restores focus',async()=>{
 const ui=setup();try{
 await act(async()=>ui.root.render(<SourceWindow target={target} load={async()=>response()}/>));
 await click(ui.node,'Open stored copy');
 const cell=ui.node.querySelector('[aria-label="Cited cell"]');assert.equal(cell?.textContent,'7,710');assert.equal(document.activeElement,cell);
 assert.equal(ui.node.querySelector('caption')?.textContent,'Retained source rows · cited cell outlined');
 assert.ok(ui.node.textContent?.includes('Confidential'));assert.ok(ui.node.textContent?.includes(':'));
 assert.equal(ui.node.querySelectorAll('th[scope="col"]').length,3);
 await click(ui.node,'Back to source details');assert.equal(document.activeElement?.textContent,'Open stored copy');
 }finally{await ui.close();}
});

test('P6 stored cell centres in both axes and publisher column codes stay in tooltips',async()=>{
 const ui=setup();const scrolls:unknown[]=[];
 (window.HTMLElement.prototype as any).scrollIntoView=function(options:unknown){scrolls.push(options);};
 try{await act(async()=>ui.root.render(<SourceWindow target={target} load={async()=>response()}/>));await click(ui.node,'Open stored copy');
 assert.deepEqual(scrolls.at(-1),{block:'center',inline:'center',behavior:'instant',container:'nearest'});
 assert.equal(ui.node.querySelector('th[title="OBS_VALUE"]')?.textContent,'Value');
 assert.equal(ui.node.querySelector('th[title="geo"]')?.textContent,'Country');
 assert.equal(ui.node.querySelector('th[title="OBS_FLAG"]')?.textContent,'Status flags');
 }finally{await ui.close();}
});

test('P9 words use generated units and the response flag vocabulary; codes remain descriptions and tooltips',async()=>{
 const ui=setup();const data=response();data.window!.header=['unit','OBS_FLAG','OBS_STATUS','OBS_VALUE'];
 data.window!.rows=[['MIO_PKM','p','p','001.2300'],['UNKNOWN','x','',''],['__proto__','constructor','toString','p']];
 data.window!.flags_legend={p:'provisional from this publisher'};data.window!.focus={r:0,c:3};
 try{await act(async()=>ui.root.render(<SourceWindow target={target} load={async()=>data}/>));await click(ui.node,'Open stored copy');
 const rows=ui.node.querySelectorAll('tbody tr');const cells=rows[0].querySelectorAll('td');
 assert.equal(cells[0].textContent,'million passenger-km');assert.equal(cells[0].title,'MIO_PKM');assert.match(cells[0].getAttribute('aria-description')??'',/MIO_PKM/);
 assert.equal(cells[1].textContent,'provisional from this publisher');assert.equal(cells[1].title,'p');assert.match(cells[1].getAttribute('aria-description')??'',/p/);
 assert.equal(cells[2].textContent,'provisional from this publisher');assert.equal(cells[3].textContent,'001.2300');
 assert.deepEqual([...rows[1].querySelectorAll('td')].map(c=>c.textContent),['UNKNOWN','x','','']);
 assert.deepEqual([...rows[2].querySelectorAll('td')].map(c=>c.textContent),['__proto__','constructor','toString','p']);
 assert.equal(data.window!.rows[0][0],'MIO_PKM','retained source data is immutable');
 }finally{await ui.close();}
});

test('late response A cannot replace B even when transport ignores abort',async()=>{
 const ui=setup();const a=deferred<SourceWindowResponse>();const b=deferred<SourceWindowResponse>();const other={...target,evidence_id:'00000000-0000-4000-8000-000000000099'};const signals:AbortSignal[]=[];
 const load=(t:SourceTarget,s:AbortSignal)=>{signals.push(s);return t.evidence_id===target.evidence_id?a.promise:b.promise;};
 try{
 await act(async()=>ui.root.render(<SourceWindow target={target} load={load}/>));await click(ui.node,'Open stored copy');assert.ok(ui.node.textContent?.includes('Loading retained source'));
 await act(async()=>ui.root.render(<SourceWindow target={other} load={load}/>));assert.equal(signals[0].aborted,true);
 const fresh=response(other);fresh.window!.rows[0][1]='B';await act(async()=>b.resolve(fresh));await act(async()=>a.resolve(response()));
 assert.equal(ui.node.querySelector('[aria-label="Cited cell"]')?.textContent,'B');
 }finally{await ui.close();}
});

test('one source can retry while the other stays usable; publisher text is inert',async()=>{
 const ui=setup();let attempts=0;const load=async()=>{if(++attempts===1)throw Error('secret path');const r=response();r.window!.rows[0][1]='<img src=x onerror=alert(1)>';return r;};
 try{
 await act(async()=>ui.root.render(<><SourceWindow target={target} load={load}/><SourceWindow target={{...target,evidence_id:'other'}} load={async()=>response()}/></>));
 await click(ui.node,'Open stored copy');assert.ok(!ui.node.textContent?.includes('secret path'));await click(ui.node,'Retry stored copy');
 assert.equal(ui.node.querySelector('[aria-label="Cited cell"]')?.textContent,'<img src=x onerror=alert(1)>');assert.equal(ui.node.querySelector('img'),null);
 await click(ui.node,'Open stored copy');assert.equal(ui.node.querySelectorAll('table').length,2);
 }finally{await ui.close();}
});

test('unavailable window retains capture details and safe secondary publisher link',async()=>{
 const ui=setup();const original=globalThis.fetch;
 globalThis.fetch=async()=>new Response(JSON.stringify({schema_version:1,target,window:null,unavailable:{code:'NOT_STORED',retryable:true}}));
 try{
 await act(async()=>ui.root.render(<Inspector data={{captures:[{source_target:target,publisher:'Publisher',title:'Rows',requested_uri:'https://example.test/',observation:{value_num:'7710'},record:{}}],calculation:{formula:'difference'}}} onClose={()=>{}}/>));
 await click(ui.node,'Open stored copy');assert.ok(ui.node.textContent?.includes('Stored bytes are unavailable'));assert.ok(ui.node.textContent?.includes('Recorded calculation'));
 assert.equal(ui.node.querySelector('a')?.textContent,'At publisher');assert.ok(ui.node.textContent?.includes('7,710'));
 }finally{globalThis.fetch=original;await ui.close();}
});

test('late metadata inspection cannot reopen an obsolete selection',async()=>{
 const original=globalThis.fetch;const a=deferred<Response>();const b=deferred<Response>();let result:any;
 globalThis.fetch=(input:any)=>String(input).includes('/A?')?a.promise:b.promise;
 try{const services=createServices(v=>{result=v;});services.onEvidence?.('A','run');services.onEvidence?.('B','run');
 b.resolve(new Response(JSON.stringify({captures:[{title:'B'}]})));await new Promise(r=>setTimeout(r,0));
 a.resolve(new Response(JSON.stringify({captures:[{title:'A'}]})));await new Promise(r=>setTimeout(r,0));assert.equal(result.captures[0].title,'B');
 }finally{globalThis.fetch=original;}
});
