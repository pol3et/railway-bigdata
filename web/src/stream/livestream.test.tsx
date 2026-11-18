import test from 'node:test';
import assert from 'node:assert/strict';
import {createServices} from './services';
import {createBoardStore} from '../board/store';
import type {ShellPart} from '../board/types';
import type {Snapshot} from './types';
import recorded from '../conversation/__tests__/clarification-turn.json';

const run='89c3500d-653a-468b-9892-f99d5b544c78',reportId='report';
const parts=structuredClone(recorded) as ShellPart[];
const snapshot=():Snapshot=>({report_version:0,layout:[],feedback:[],title:'Recorded clarification',conversation_id:'conversation',
 user_messages:[{id:'user',text:'Km of rails in austria overtime and why',run_id:run,action:null,answer_to:null}],
 parts:[],cursors:{},active_run_ids:[run]});
const frame=(p:ShellPart)=>`id: ${p.seq}\ndata: ${JSON.stringify(p)}\n\n`;
const replay=()=>new Response(parts.map(frame).join('')+'data: [DONE]\n\n');
const tick=()=>new Promise<void>(resolve=>setImmediate(resolve));
async function until(condition:()=>boolean){for(let i=0;i<30&&!condition();i++)await tick();assert.ok(condition(),'expected delivery did not occur');}

test('terminal before subscription replays a no-step answer without a display dependency',async t=>{
 const requests:string[]=[];
 t.mock.method(globalThis,'fetch',async(url:unknown)=>{
  requests.push(String(url));
  if(String(url).startsWith('/api/reports/'))return Response.json(snapshot());
  if(String(url).endsWith('/display'))return Response.json({error:'unavailable'},{status:503});
  return replay(); // The run is already finished before this subscription.
 });
 const services=createServices(()=>{});await services.loadReport(reportId);
 const store=createBoardStore({reportId});
 const stop=services.subscribe!(reportId,(part,id)=>store.getState().applyPart(part,id),()=>{});
 try{
  await until(()=>store.getState().activeRuns[run]===false);
  assert.equal(Object.values(store.getState().parts).length,2);
  assert.equal(Object.values(store.getState().parts)[0].type,'data-answer');
  assert.equal(requests.filter(url=>url.endsWith('/display')).length,0,'empty claims need no resolution');
 }finally{stop();store.dispose();}
});

test('a failed display lookup cannot hide the terminal or replay the run forever',async t=>{
 const withClaims=structuredClone(parts);
 if(withClaims[0].type==='data-answer')withClaims[0].data.claims=[{id:'claim',text:'A checked statement.',relation:'observed',
  valueRefs:[],quoteRefs:[],evidenceIds:[],corroboratedBy:[],independence:null}];
 t.mock.method(globalThis,'fetch',async(url:unknown)=>String(url).startsWith('/api/reports/')?Response.json(snapshot()):
  String(url).endsWith('/display')?Response.json({error:'unavailable'},{status:503}):new Response(withClaims.map(frame).join('')));
 const services=createServices(()=>{});await services.loadReport(reportId);
 const received:ShellPart[]=[];const stop=services.subscribe!(reportId,p=>received.push(p),()=>{});
 try{await until(()=>received.some(p=>p.type==='data-run'));assert.deepEqual(received.map(p=>p.seq),[1,2]);}
 finally{stop();}
});

test('an unsubscribed reader cannot consume events or advance the replacement subscriber cursor',async t=>{
 let deliver!:(r:Response)=>void;
 const first=new Promise<Response>(resolve=>{deliver=resolve;});let reads=0;
 t.mock.method(globalThis,'fetch',async(url:unknown)=>{
  if(String(url).startsWith('/api/reports/'))return Response.json(snapshot());
  if(String(url).endsWith('/display'))return Response.json({claims:[]});
  return ++reads===1?first:replay();
 });
 const services=createServices(()=>{});await services.loadReport(reportId);
 const stale:ShellPart[]=[],received:ShellPart[]=[];
 const stop=services.subscribe!(reportId,p=>stale.push(p),()=>{});stop();
 deliver(replay());await tick();await tick();
 const stopNext=services.subscribe!(reportId,p=>received.push(p),()=>{});
 try{await until(()=>received.some(p=>p.type==='data-run'));assert.deepEqual(stale,[]);assert.deepEqual(received.map(p=>p.seq),[1,2]);}
 finally{stopNext();}
});

test('completed subscription can replay its stored events to a replacement view',async t=>{
 t.mock.method(globalThis,'fetch',async(url:unknown)=>String(url).startsWith('/api/reports/')?Response.json(snapshot()):
  String(url).endsWith('/display')?Response.json({claims:[]}):replay());
 const services=createServices(()=>{});await services.loadReport(reportId);
 const first:ShellPart[]=[],second:ShellPart[]=[];
 const stop=services.subscribe!(reportId,p=>first.push(p),()=>{});
 await until(()=>first.some(p=>p.type==='data-run'));stop();
 const stopNext=services.subscribe!(reportId,p=>second.push(p),()=>{});
 try{await until(()=>second.some(p=>p.type==='data-run'));assert.deepEqual(second.map(p=>p.seq),[1,2]);}
 finally{stopNext();}
});

test('a hung display request times out so a completed run becomes idle',async t=>{
 t.mock.timers.enable({apis:['setTimeout']});
 const withClaims=structuredClone(parts);
 if(withClaims[0].type==='data-answer')withClaims[0].data.claims=[{id:'claim',text:'A checked statement.',relation:'observed',
  valueRefs:[],quoteRefs:[],evidenceIds:[],corroboratedBy:[],independence:null}];
 let displaying=false,aborted=false;
 t.mock.method(globalThis,'fetch',async(url:unknown,init?:RequestInit)=>{
  if(String(url).startsWith('/api/reports/'))return Response.json(snapshot());
  if(String(url).endsWith('/display')){
   displaying=true;
   return new Promise<Response>((_,reject)=>init?.signal?.addEventListener('abort',()=>{aborted=true;reject(init.signal?.reason);},{once:true}));
  }
  return new Response(withClaims.map(frame).join(''));
 });
 const services=createServices(()=>{});await services.loadReport(reportId);
 const received:ShellPart[]=[];const stop=services.subscribe!(reportId,p=>received.push(p),()=>{});
 try{await until(()=>displaying);t.mock.timers.tick(5000);await until(()=>received.some(p=>p.type==='data-run'));
  assert.equal(aborted,true);assert.deepEqual(received.map(p=>p.seq),[1,2]);}
 finally{stop();}
});

test('an empty interrupted stream backs off before replaying the stored terminal',async t=>{
 t.mock.timers.enable({apis:['setTimeout']});let attempts=0;
 t.mock.method(globalThis,'fetch',async(url:unknown)=>{
  if(String(url).startsWith('/api/reports/'))return Response.json(snapshot());
  attempts++;
  if(attempts>3)throw new Error('test transport rate limit');
  return attempts===1?new Response('data: [DONE]\n\n'):replay();
 });
 const services=createServices(()=>{});await services.loadReport(reportId);
 const received:ShellPart[]=[];const stop=services.subscribe!(reportId,p=>received.push(p),()=>{});
 try{await tick();assert.equal(attempts,1,'closed streams must not spin or lose their pending run');
  t.mock.timers.tick(500);await until(()=>received.some(p=>p.type==='data-run'));assert.deepEqual(received.map(p=>p.seq),[1,2]);}
 finally{stop();}
});

test('reconnect resumes the delivered sequence and ignores a duplicate answer',async t=>{
 t.mock.timers.enable({apis:['setTimeout']});const urls:string[]=[];
 t.mock.method(globalThis,'fetch',async(url:unknown)=>{
  if(String(url).startsWith('/api/reports/'))return Response.json(snapshot());
  urls.push(String(url));return urls.length===1?new Response(frame(parts[0])):replay();
 });
 const services=createServices(()=>{});await services.loadReport(reportId);
 const received:ShellPart[]=[];const stop=services.subscribe!(reportId,p=>received.push(p),()=>{});
 try{await until(()=>received.length===1);await tick();t.mock.timers.tick(500);
  await until(()=>received.some(p=>p.type==='data-run'));
  assert.deepEqual(urls,[`/api/runs/${run}/events?after_seq=0`,`/api/runs/${run}/events?after_seq=1`]);
  assert.deepEqual(received.map(p=>p.seq),[1,2]);}
 finally{stop();}
});
