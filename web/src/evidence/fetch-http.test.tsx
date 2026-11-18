import test from 'node:test';
import assert from 'node:assert/strict';
import {readFetch,requestFetch} from './fetch';

const payload={conversation_id:'00000000-0000-4000-8000-000000000001',request_id:'00000000-0000-4000-8000-000000000002',offer_id:'00000000-0000-4000-8000-000000000003'};

test('fetch HTTP sends only the stored offer and stable request identity',async()=>{
 const original=globalThis.fetch;const calls:{url:string;init?:RequestInit}[]=[];
 globalThis.fetch=async(input,init)=>{calls.push({url:String(input),init});return new Response(JSON.stringify({duplicate:false,status:{offer_id:payload.offer_id,state:'queued'}}),{status:202});};
 try{await requestFetch(payload,new AbortController().signal);
  assert.equal(calls[0].url,'/api/fetch');assert.equal(calls[0].init?.cache,'no-store');assert.deepEqual(JSON.parse(String(calls[0].init?.body)),payload);
 }finally{globalThis.fetch=original;}
});

test('reload uses offer lookup without a request body or mutation',async()=>{
 const original=globalThis.fetch;
 globalThis.fetch=async(input,init)=>{assert.match(String(input),/fetch\/offers\/.*\?conversation_id=/);assert.equal(init?.method,'GET');assert.equal(init?.body,undefined);return new Response(JSON.stringify({status:null}));};
 try{assert.equal(await readFetch(payload.conversation_id,payload.offer_id,new AbortController().signal),null);}
 finally{globalThis.fetch=original;}
});

test('durable refusal is displayed; private server errors are not echoed',async()=>{
 const original=globalThis.fetch;
 try{globalThis.fetch=async()=>new Response(JSON.stringify({duplicate:false,status:{offer_id:payload.offer_id,state:'failed'}}),{status:422});
  assert.equal((await requestFetch(payload,new AbortController().signal)).state,'failed');
  globalThis.fetch=async()=>new Response(JSON.stringify({code:'private details',message:'private payload'}),{status:503});
  await assert.rejects(requestFetch(payload,new AbortController().signal),/temporarily unavailable/);
 }finally{globalThis.fetch=original;}
});

test('response for a different offer is rejected',async()=>{
 const original=globalThis.fetch;
 globalThis.fetch=async()=>new Response(JSON.stringify({status:{offer_id:'different',state:'parsed'}}));
 try{await assert.rejects(readFetch(payload.conversation_id,payload.offer_id,new AbortController().signal),/offer changed/);}
 finally{globalThis.fetch=original;}
});
