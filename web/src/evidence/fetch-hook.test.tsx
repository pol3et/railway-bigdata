import test from 'node:test';
import assert from 'node:assert/strict';
import React,{act} from 'react';
import {JSDOM} from 'jsdom';
import {createRoot} from 'react-dom/client';
import {Dock} from '../conversation/Dock';
import {createBoardStore} from '../board/store';
import {createServices} from '../stream/services';
import type {FetchStatus} from '../generated/contracts';

const reportId='00000000-0000-4000-8000-000000000001',conversationId='00000000-0000-4000-8000-000000000002';
const offerId='00000000-0000-4000-8000-000000000003',runId='00000000-0000-4000-8000-000000000004';
const action={kind:'ask_patch' as const,stored_ask_ref:{ask_id:'00000000-0000-4000-8000-000000000005',version:1},patch_ref:'00000000-0000-4000-8000-000000000006'};
const parsed:FetchStatus={request_id:'00000000-0000-4000-8000-000000000007',offer_id:offerId,state:'parsed',terminal:true,
 message:'Stored and read.',error_code:null,retry_after_ms:null,artifact_sha:'a'.repeat(64),document_id:runId,reading_id:runId,
 ask_again:{id:'again',label:'Ask again',consequence:'Fresh snapshot; keeps this answer.',action}};

test('answer hook restores status and dispatches Ask again through the typed chip path',async()=>{
 const dom=new JSDOM('<div id="root"></div>',{url:'http://localhost'});Object.assign(globalThis,{window:dom.window,document:dom.window.document,HTMLElement:dom.window.HTMLElement,IS_REACT_ACT_ENVIRONMENT:true});
 const store=createBoardStore({reportId});const root=createRoot(document.getElementById('root')!);const read:unknown[]=[],sent:unknown[]=[],searchReads:unknown[]=[];
 const part={type:'data-answer' as const,id:'a:'+runId,data:{status:'partial' as const,reason:'pending_fetch' as const,answerType:'coverage' as const,
  claims:[],verdicts:[],coverage:[],widgetRefs:[],limitations:[],question:null,nextActions:[{kind:'fetch_source' as const,label:'Fetch source',ref:offerId},
   {kind:'search_web' as const,label:'Search the web',ref:'search-offer'}]}};
 store.getState().applyPart(part,runId);
 try{
  await act(async()=>root.render(<Dock store={store} onFetch={async()=>parsed}
   onReadWebSearch={async(report,offer)=>{searchReads.push({report,offer});return {offer:{offer_version:1},attempts:[],keeps:[],budget:{session_remaining:3,campaign_remaining:50},availability:'key_missing'} as any;}}
   onFetchStatus={async req=>{read.push(req);return parsed;}} onApplyAskPatch={async req=>{sent.push(req);}}/>));
  assert.deepEqual(read,[{reportId,offerId}]);
  assert.deepEqual(searchReads,[{report:reportId,offer:'search-offer'}]);
  assert.match(document.body.textContent??'',/Web search is not configured/);
  const button=Array.from(document.querySelectorAll('button')).find(b=>b.textContent==='Ask again');assert.ok(button);
  await act(async()=>button.click());assert.deepEqual(sent,[{reportId,action:{kind:'ask_patch',storedAskRef:{askId:action.stored_ask_ref.ask_id,version:1},patchRef:action.patch_ref}}]);
  assert.deepEqual(store.getState().parts[runId+':a:'+runId].data,part.data);
 }finally{await act(async()=>root.unmount());store.dispose();dom.window.close();}
});

test('workspace fetch service preserves request identity and sends no client source or patch',async()=>{
 const original=globalThis.fetch;const posts:Record<string,unknown>[]=[];
 globalThis.fetch=async(input,init)=>{
  if(String(input)==='/api/reports/'+reportId)return new Response(JSON.stringify({title:'Saved',conversation_id:conversationId,user_messages:[],parts:[],cursors:{},active_run_ids:[],widgets:[]}));
  if(String(input)==='/api/fetch'){posts.push(JSON.parse(String(init?.body)));return new Response(JSON.stringify({duplicate:posts.length>1,status:parsed}),{status:202});}
  assert.match(String(input),/\/api\/fetch\/offers\//);assert.equal(init?.method,'GET');return new Response(JSON.stringify({status:parsed}));
 };
 try{const api=createServices(()=>{});await api.loadReport(reportId);const signal=new AbortController().signal;
  assert.ok(api.onFetch&&api.onFetchStatus);
  await api.onFetch({reportId,runId,offerId},signal);await api.onFetch({reportId,runId,offerId},signal);
  assert.equal(posts.length,2);assert.deepEqual(posts[0],posts[1]);assert.deepEqual(Object.keys(posts[0]).sort(),['conversation_id','offer_id','request_id']);
  assert.equal(posts[0].conversation_id,conversationId);assert.equal((await api.onFetchStatus({reportId,offerId},signal))?.state,'parsed');
 }finally{globalThis.fetch=original;}
});
