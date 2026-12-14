import './__tests__/dom';
import React, {act} from 'react';
import test from 'node:test';
import assert from 'node:assert/strict';
import {createRoot} from 'react-dom/client';
import {JSDOM} from 'jsdom';
import {Dock} from './Dock';
import {ReportHeader} from '../shell/ReportHeader';
import {createBoardStore} from '../board/store';
import {historyFixture} from '../board/__tests__/history-fixture';
import type {ShellPart} from '../board/types';
import {action, alternative} from '../stream/agentic-fixtures';
import recorded from './__tests__/failed-turn.json';

const runId='50680471-f4d7-48e4-a9f4-eb83f02d95f7', reportId='failed-report';
const cause='The analysis model is unavailable. Saved options do not need the model.';
const parts=()=>structuredClone(recorded) as ShellPart[];
const terminal=()=>parts().find(p=>p.type==='data-run')!;
const apply=(store:ReturnType<typeof createBoardStore>,origin:'live'|'replay'='live')=>parts().forEach(p=>store.getState().applyPart(p,runId,origin));
async function mount(fn:(host:HTMLElement,render:(node:React.ReactNode)=>Promise<void>)=>Promise<void>){
 const dom=new JSDOM('<div id="root"></div>',{url:'https://failure.test',pretendToBeVisual:true});
 const saved=Object.getOwnPropertyDescriptors(globalThis);
 const globals={window:dom.window,document:dom.window.document,HTMLElement:dom.window.HTMLElement,Element:dom.window.Element,Node:dom.window.Node,
  IS_REACT_ACT_ENVIRONMENT:true,requestAnimationFrame:dom.window.requestAnimationFrame.bind(dom.window),cancelAnimationFrame:dom.window.cancelAnimationFrame.bind(dom.window)};
 Object.assign(globalThis,globals);const host=document.getElementById('root')!,root=createRoot(host);
 try{await fn(host,async node=>{await act(async()=>root.render(node));});}
 finally{await act(async()=>root.unmount());dom.window.close();for(const key of Object.keys(globals)){if(saved[key])Object.defineProperty(globalThis,key,saved[key]);else Reflect.deleteProperty(globalThis,key);}}
}
function idle(host:HTMLElement){
 assert.equal(host.querySelector('[aria-label="Stop"]'),null,'terminal run has no stop button');
 assert.ok(host.querySelector('[aria-label="Send question"]'),'send returns');
 assert.doesNotMatch(host.textContent!,/Working · you can keep typing|Updating report…/);
}
function surface(store:ReturnType<typeof createBoardStore>){return <><ReportHeader store={store} title="Failed statistics" chatExpanded toggleChat={()=>{}}/><Dock store={store}/></>;}

test('proposed edit visibly waits for human approval without a saved change or answer claim',async()=>{
 const store=createBoardStore({reportId});
 const end=terminal();
 store.getState().applyPart({...end,data:{...end.data,status:'awaiting_approval',finishReason:'approval_required',widgetIds:[]}},runId);
 try{await mount(async(host,render)=>{
  await render(<Dock store={store}/>);
  assert.equal(host.querySelector('.run-status[data-status="awaiting_approval"]')?.textContent,'Waiting: this step needs approval.');
  assert.equal(Object.keys(store.getState().widgets).length,0);
  assert.equal(store.getState().activeRuns[runId],false);
  assert.doesNotMatch(host.textContent!,/Change applied|Saved successfully/);
  idle(host);
 });}finally{store.dispose();}
});

test('failed-turn: cause appears once, in the status line with Retry and checked alternatives',async()=>{
 const store=createBoardStore({reportId});apply(store,'replay');
 store.getState().applyPart({type:'data-suggestions',id:'suggestions',data:{kind:'ask_patch',items:[alternative]}},runId);
 const retries:string[]=[],patches:unknown[]=[];
 try{await mount(async(host,render)=>{
  await render(<Dock store={store} onRetry={async run=>{retries.push(run);}} onApplyAskPatch={async request=>{patches.push(request);}}/>);
  assert.equal(host.textContent!.split(cause).length-1,1);
  const status=host.querySelector('.run-status')!;
  assert.match(status.textContent!,/Failed: The analysis model is unavailable/);
  assert.doesNotMatch(host.querySelector('.work')!.textContent!,/The analysis model is unavailable/);
  assert.match(host.querySelector('.work-trigger')!.textContent!,/Stopped.*analysis/i);
  assert.doesNotMatch(host.textContent!,/Statistics could not run/);
  const retry=[...status.querySelectorAll('button')].find(b=>b.textContent==='Retry');assert.ok(retry);
  const choice=[...status.querySelectorAll('button')].find(b=>b.textContent?.includes(alternative.label));assert.ok(choice);
  await act(async()=>retry.click());assert.deepEqual(retries,[runId]);
  await act(async()=>choice.click());assert.deepEqual(patches,[{reportId,action}]);
 });}finally{store.dispose();}
});

for(const [status,reason,label] of [['failed','MODEL_UNAVAILABLE','Failed'],['cancelled','CANCELLED','Stopped'],['failed','TIMEOUT','Timed out']] as const){
 test(`failed-turn: ${label.toLowerCase()} step never has a success icon`,async()=>{
  const store=createBoardStore({reportId});const stream=parts();
  // Cancellation and timeout can end a running step without a final progress update.
  const progress=stream[status==='cancelled'||reason==='TIMEOUT'?0:1];
  store.getState().applyPart(progress,runId);
  const end=terminal();store.getState().applyPart({...end,data:{...end.data,status,finishReason:reason}},runId);
  try{await mount(async(host,render)=>{
   await render(<Dock store={store}/>);
   const row=host.querySelector('.work-timeline > li')!;
   assert.ok(row.querySelector(`[role="img"][aria-label="${label}"]`));
   assert.equal(row.querySelector('path[d="m4 10 4 4 8-8"]'),null);
   assert.equal(host.querySelector('.working-line-runner'),null);
  });}finally{store.dispose();}
 });
}

for(const status of ['completed','partial','refused','failed','cancelled','needs_input','awaiting_approval'] as const){
 test(`failed-turn: cached history cannot revive a ${status} run`,async()=>{
  const fixture=historyFixture(0);
  const history={...fixture.history,preview:async()=>({...fixture.snapshot(),active_run_ids:[runId]})};
  const store=createBoardStore({reportId,layoutRepository:fixture.layout,historyRepository:history});
  store.getState().applyPart(parts()[0],runId);
  await store.getState().loadHistory(true); // Cache v0 while the run is active.
  try{await mount(async(host,render)=>{
   await render(surface(store));assert.match(host.textContent!,/Updating report…/);assert.ok(host.querySelector('[aria-label="Stop"]'));
   await act(async()=>{const end=terminal();store.getState().applyPart({...end,data:{...end.data,status}},runId);await store.getState().loadHistory(true);});
   assert.equal(store.getState().activeRuns[runId],false,'cached active_run_ids must not undo a terminal receipt');
   idle(host);
   await act(async()=>{store.getState().applyPart(parts()[0],runId);store.getState().applyPart({...parts()[0],seq:99},runId);await store.getState().loadHistory(true);});
   idle(host);
  });}finally{store.dispose();}
 });
}

test('failed-turn: a late history response respects the terminal and retains a different active run',async()=>{
 const fixture=historyFixture(0);let release!:(value:ReturnType<typeof fixture.snapshot>)=>void;
 const pending=new Promise<ReturnType<typeof fixture.snapshot>>(resolve=>{release=resolve;});
 const store=createBoardStore({reportId,historyRepository:{...fixture.history,preview:()=>pending}});
 store.getState().applyPart(parts()[0],runId);store.getState().applyPart(parts()[0],'other-run');
 const read=store.getState().loadHistory(true);await Promise.resolve();
 store.getState().applyPart(terminal(),runId);
 release({...fixture.snapshot(),active_run_ids:[runId,'other-run']});await read;await store.getState().loadHistory(true);
 try{assert.equal(store.getState().activeRuns[runId],false);assert.equal(store.getState().activeRuns['other-run'],true);}
 finally{store.dispose();}
});

test('failed-turn: live failed disclosure stays open; reopening keeps one cause and no busy state',async t=>{
 t.mock.timers.enable({apis:['setTimeout']});
 const store=createBoardStore({reportId});store.getState().applyPart(parts()[0],runId);
 try{await mount(async(host,render)=>{
  await render(surface(store));await act(async()=>apply(store));await act(async()=>t.mock.timers.tick(1000));
  assert.equal(host.querySelector('.work-trigger')!.getAttribute('aria-expanded'),'true');
  assert.equal(host.querySelector('.conversation-history')!.textContent!.split(cause).length-1,1);idle(host);
  const reopened=createBoardStore({reportId});apply(reopened,'replay');
  try{await render(<React.Fragment key="reopen">{surface(reopened)}</React.Fragment>);
   assert.equal(host.textContent!.split(cause).length-1,1);idle(host);
   assert.equal(host.querySelector('.work-trigger')!.getAttribute('aria-expanded'),'false');
   assert.equal(host.querySelector('[data-live]'),null);
  }finally{reopened.dispose();}
 });}finally{store.dispose();}
});

for(const decision of ['accepted','rejected'] as const){
 test(`approval ${decision} replaces waiting live and on reload with a ready composer`,async t=>{
  const store=createBoardStore({reportId});
  const readRunDetails=async()=>{const r=await fetch('/receipt');return r.json();};
  let approval={status:'pending',applied:false,version:null} as {status:string;applied:boolean;version:number|null};
  t.mock.method(globalThis,'fetch',async()=>Response.json({approval,calls:[{model_id:'fixture-hosted-model',profile:'hosted',settled_micro_usd:123,reserved_micro_usd:0}],guards:[{name:'isolation_prefix',outcome:'applied'}]}));
  store.getState().applyPart(parts()[0],runId);
  const end=terminal();store.getState().applyPart({...end,data:{...end.data,status:'awaiting_approval',finishReason:'APPROVAL_REQUIRED',widgetIds:[]}},runId);
  try{await mount(async(host,render)=>{
   await render(<Dock store={store} readRunDetails={readRunDetails}/>);
   assert.match(host.textContent!,/Waiting: this step needs approval/);
   approval={status:decision,applied:decision==='accepted',version:decision==='accepted'?2:null};
   await act(async()=>store.getState().refreshApprovals());
   assert.match(host.textContent!,decision==='accepted'?/Change applied — version 2/:/Change rejected — the saved chart is unchanged/);
   assert.doesNotMatch(host.textContent!,/Waiting for your choice|this step needs approval/);
   assert.match(host.textContent!,/fixture-hosted-model.*\$0.000123 settled/);
   assert.match(host.textContent!,/Evidence guards.*isolation_prefix.*applied/);
   idle(host);
   await render(<Dock key="reopened" store={store} readRunDetails={readRunDetails}/>);
   assert.doesNotMatch(host.textContent!,/Waiting for your choice|this step needs approval/);
   idle(host);
  });}finally{store.dispose();}
 });
}

test('opening a named guard keeps the evidence work visible after answer arrival',async()=>{
 const store=createBoardStore({reportId});
 const readRunDetails=async()=>({calls:[],approval:null,guards:[{name:'isolation_prefix',outcome:'applied' as const}]});
 store.getState().applyPart(parts()[0],runId);
 try{await mount(async(host,render)=>{
  await render(<Dock store={store} readRunDetails={readRunDetails}/>);
  await act(async()=>{
   store.getState().applyPart({type:'data-answer',id:'guard-answer',data:{status:'completed',reason:null,answerType:'passage',claims:[],verdicts:[],coverage:[],widgetRefs:[],limitations:[],question:null,nextActions:[]}},runId);
   const end=terminal();store.getState().applyPart({...end,data:{...end.data,status:'completed',finishReason:'answered',widgetIds:[]}},runId);
  });
  const guard=[...host.querySelectorAll('summary')].find(s=>s.textContent==='Evidence guards');assert.ok(guard);
  await act(async()=>guard.click());
  await act(async()=>{await new Promise(resolve=>setTimeout(resolve,700));});
  assert.equal(host.querySelector('.work-trigger')?.getAttribute('aria-expanded'),'true');
 });}finally{store.dispose();}
});
