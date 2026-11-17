import test from 'node:test';
import assert from 'node:assert/strict';
import React, {act} from 'react';
import {createRoot} from 'react-dom/client';
import {JSDOM} from 'jsdom';
import {FetchControl} from './FetchStatus';
import type {FetchStatus} from '../generated/contracts';

const offer='00000000-0000-4000-8000-000000000001';
function status(state:FetchStatus['state']='queued'):FetchStatus{return {request_id:'00000000-0000-4000-8000-000000000002',offer_id:offer,state,
 terminal:['parsed','failed'].includes(state),message:state==='failed'?'Publisher permission refused.':state,error_code:state==='failed'?'RIGHTS_DENIED':null,
 retry_after_ms:2000,artifact_sha:null,document_id:null,reading_id:null,ask_again:state==='parsed'?{id:'retry',label:'Ask again',consequence:'Uses a fresh snapshot.',
 action:{kind:'ask_patch',stored_ask_ref:{ask_id:'00000000-0000-4000-8000-000000000003',version:1},patch_ref:'00000000-0000-4000-8000-000000000004'}}:null};}
function setup(){const dom=new JSDOM('<div id="root"></div>',{url:'http://localhost'});Object.assign(globalThis,{window:dom.window,document:dom.window.document,HTMLElement:dom.window.HTMLElement,IS_REACT_ACT_ENVIRONMENT:true});
 const node=document.getElementById('root')!;const root=createRoot(node);return {node,root,close:async()=>{await act(async()=>root.unmount());dom.window.close();}};}
function deferred<T>(){let resolve!:(v:T)=>void;const promise=new Promise<T>(r=>resolve=r);return {resolve,promise};}

test('duplicate clicks enqueue once and show durable queued state',async()=>{
 const ui=setup();let calls=0;const response=deferred<FetchStatus>();
 try{await act(async()=>ui.root.render(<FetchControl offerId={offer} label="Fetch source" read={async()=>null} request={async()=>{calls++;return response.promise;}}/>));
 const button=ui.node.querySelector('button')!;await act(async()=>{button.click();button.click();});assert.equal(calls,1);
 await act(async()=>response.resolve(status()));assert.match(ui.node.textContent??'',/queued/i);assert.equal(button.disabled,true);
 }finally{await ui.close();}
});

test('reload reads server progress without posting and can offer Ask again',async()=>{
 const ui=setup();let calls=0;let action:unknown;
 try{await act(async()=>ui.root.render(<FetchControl offerId={offer} label="Fetch source" read={async()=>status('parsed')} request={async()=>{calls++;return status();}} onAskAgain={async a=>{action=a;}}/>));
 assert.equal(calls,0);const button=Array.from(ui.node.querySelectorAll('button')).find(b=>b.textContent==='Ask again')!;
 assert.ok(button);await act(async()=>button.click());assert.deepEqual(action,status('parsed').ask_again!.action);
 }finally{await ui.close();}
});

test('rights refusal is terminal, rendered as text, and never offers retry chip',async()=>{
 const ui=setup();const value={...status('failed'),message:'<img src=x onerror=bad()> Permission refused.'};
 try{await act(async()=>ui.root.render(<FetchControl offerId={offer} label="Fetch source" read={async()=>value} request={async()=>status()}/>));
 assert.equal(ui.node.querySelector('img'),null);assert.match(ui.node.querySelector('[role="alert"]')?.textContent??'',/Permission refused/);
 assert.equal(ui.node.textContent?.includes('Ask again'),false);
 }finally{await ui.close();}
});

test('unmount aborts request and a late answer cannot replace a new offer',async()=>{
 const ui=setup();const old=deferred<FetchStatus|null>();let signal:AbortSignal|undefined;
 const read=async(id:string,s:AbortSignal)=>{if(id===offer){signal=s;return old.promise;}return status('failed');};
 try{await act(async()=>ui.root.render(<FetchControl offerId={offer} label="First" read={read} request={async()=>status()}/>));
 await act(async()=>ui.root.render(<FetchControl offerId="other" label="Second" read={read} request={async()=>status()}/>));assert.equal(signal?.aborted,true);
 await act(async()=>old.resolve(status('parsed')));assert.equal(ui.node.textContent?.includes('Ask again'),false);
 }finally{await ui.close();}
});

test('lost POST response recovers from server without a second POST',async()=>{
 const ui=setup();let posts=0,reads=0;
 const read=async()=>++reads===1?null:status('parsed');
 try{await act(async()=>ui.root.render(<FetchControl offerId={offer} label="Fetch source" read={read} request={async()=>{posts++;throw Error('private endpoint');}}/>));
 await act(async()=>ui.node.querySelector('button')!.click());assert.equal(posts,1);assert.equal(ui.node.textContent?.includes('private endpoint'),false);
 const check=Array.from(ui.node.querySelectorAll('button')).find(b=>b.textContent==='Check status')!;assert.ok(check);
 await act(async()=>check.click());assert.equal(posts,1);assert.match(ui.node.textContent??'',/parsed/);
 }finally{await ui.close();}
});
