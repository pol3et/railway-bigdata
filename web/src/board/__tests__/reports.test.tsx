import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createBoardStore } from '../store';
import { part, widget } from './fixtures';
import type { ReportLayoutPut } from '../types';
const tick = async () => { for(let i=0;i<8;i++) await Promise.resolve(); };
const storage = () => { const m=new Map<string,string>();return {getItem:(k:string)=>m.get(k)??null,setItem:(k:string,v:string)=>{m.set(k,v);},removeItem:(k:string)=>{m.delete(k);}}; };

test('rapid gestures serialize and preserve newer durable draft',async t=>{
 t.mock.timers.enable({apis:['setTimeout']});const requests:ReportLayoutPut[]=[];let finish!:(v:any)=>void;const draft=storage();
 const store=createBoardStore({reportId:'r',draftStorage:draft,layoutRepository:{load:async()=>({report_version:0,layout:[]}),save:async(_,req)=>{requests.push(req);return new Promise(r=>{finish=r;});}}});
 store.getState().applyPart(part('widget',widget(),'w'),'r');await store.getState().loadLayout();
 store.getState().changeLayout([{...store.getState().layout[0],width:6,col:1}]);t.mock.timers.tick(3000);await tick();
 store.getState().changeLayout([{...store.getState().layout[0],col:2}]);t.mock.timers.tick(3000);await tick();assert.equal(requests.length,1);
 finish({report_version:1,layout:requests[0].layout});await tick();t.mock.timers.tick(3000);await tick();assert.equal(requests.length,2);assert.equal(requests[1].base_version,1);assert.equal(requests[1].layout[0].col,2);assert.equal(JSON.parse(draft.getItem('rail-layout:r:inflight')!).client_request_id,requests[1].client_request_id);
 finish({report_version:2,layout:requests[1].layout});await tick();assert.equal(store.getState().reportVersion,2);assert.equal(draft.getItem('rail-layout:r'),null);store.dispose();
});

test('stale and legacy drafts require explicit review',async()=>{
 for(const local of [[{item_id:'w1',widget_version:1,col:1,row:0,width:6,height:4,breakpoint:'desktop'}],{schema_version:1,base_version:1,client_request_id:'x',layout:[]}]){
 const draft=storage();draft.setItem('rail-layout:r',JSON.stringify(local));let saves=0;
 const store=createBoardStore({reportId:'r',draftStorage:draft,layoutRepository:{load:async()=>({report_version:2,layout:[]}),save:async()=>{saves++;return {report_version:3,layout:[]};}}});
 await store.getState().loadLayout();assert.equal(store.getState().saveState,'conflict');assert.equal(saves,0);assert.ok(draft.getItem('rail-layout:r'));store.dispose();
 }
});

test('loading saved geometry retains new arrivals and unavailable identities',async()=>{
 const saved={item_id:'missing',widget_version:3,col:0,row:0,width:6,height:4,breakpoint:'desktop' as const};
 const store=createBoardStore({reportId:'r',layoutRepository:{load:async()=>({report_version:2,layout:[saved]}),save:async()=>({report_version:3,layout:[]})}});
 store.getState().applyPart(part('widget',widget(),'w'),'r');await store.getState().loadLayout();assert.equal(store.getState().layout.length,2);assert.deepEqual(store.getState().layout[0],saved);store.dispose();
});

import { FeedbackQueue } from '../../reports/feedback';
import type { ReportWorkspaceFeedbackPost } from '../../generated/contracts';
test('feedback retries immutable clicks and queues withdrawal behind reasons',async()=>{
 const seen:ReportWorkspaceFeedbackPost[]=[];let finish!:(x:any)=>void;
 const queue=new FeedbackQueue(async req=>{seen.push(req);return new Promise(r=>{finish=r;});});
 const first={client_request_id:'a',report_id:'r',run_id:'run',polarity:'dislike' as const,reason_tags:[],text:null,widget_versions_shown:[{widget_id:'w',version:1}]};
 const a=queue.send(first);const b=queue.send({...first,client_request_id:'b',polarity:'cleared'});await tick();assert.equal(seen.length,1);
 finish({feedback_id:'a'});await a;await tick();assert.equal(seen.length,2);assert.equal(seen[1].widget_versions_shown[0].version,1);finish({feedback_id:'b'});await b;
});

test('a replayed older receipt cannot replace a newer remote layout',async()=>{
 const draft=storage();const old={item_id:'old',widget_version:1,col:0,row:0,width:6,height:4,breakpoint:'desktop' as const};const current={...old,row:5};
 draft.setItem('rail-layout:r:inflight',JSON.stringify({schema_version:1,base_version:0,client_request_id:'sent',layout:[old]}));
 const store=createBoardStore({reportId:'r',draftStorage:draft,layoutRepository:{load:async()=>({report_version:3,layout:[current]}),save:async()=>({report_version:1,layout:[old]})}});
 await store.getState().loadLayout();await tick();assert.equal(store.getState().reportVersion,3);assert.deepEqual(store.getState().layout,[current]);store.dispose();
});

test('disabled browser storage still saves remotely and reports the local failure',async t=>{
 t.mock.timers.enable({apis:['setTimeout']});let writes=0;
 const store=createBoardStore({reportId:'r',draftStorage:{getItem:()=>{throw Error('security');},setItem:()=>{throw Error('quota');},removeItem:()=>{throw Error('security');}},layoutRepository:{load:async()=>({report_version:0,layout:[]}),save:async(_,r)=>{writes++;return {report_version:1,layout:r.layout};}}});
 await store.getState().loadLayout();store.getState().changeLayout([]);t.mock.timers.tick(3000);await tick();assert.equal(writes,1);assert.equal(store.getState().saveState,'saved');assert.equal(store.getState().storageFailed,true);store.dispose();
});

test('network retry keeps request identity; permanent rejection pauses without erasing draft',async t=>{
 t.mock.timers.enable({apis:['setTimeout']});let requests:ReportLayoutPut[]=[];const draft=storage();
 const store=createBoardStore({reportId:'r',draftStorage:draft,layoutRepository:{load:async()=>({report_version:0,layout:[]}),save:async(_,r)=>{requests.push(r);if(requests.length===1)throw Error('offline');throw Object.assign(Error('invalid'),{status:400});}}});
 store.getState().changeLayout([]);t.mock.timers.tick(3000);await tick();t.mock.timers.tick(1000);await tick();assert.deepEqual(requests[0],requests[1]);assert.equal(store.getState().saveState,'paused');t.mock.timers.tick(30000);await tick();assert.equal(requests.length,2);assert.ok(draft.getItem('rail-layout:r:inflight'));store.dispose();
});

import React,{act} from 'react';
import {createRoot} from 'react-dom/client';
import {JSDOM} from 'jsdom';
import {Tile} from '../Tile';
import {Feedback} from '../../conversation/Feedback';
test('display registry and feedback capture last good version across edit and reason races',async()=>{
 const dom=new JSDOM('<div id="root"></div>',{url:'http://localhost'});
 Object.assign(globalThis,{window:dom.window,document:dom.window.document,HTMLElement:dom.window.HTMLElement,IS_REACT_ACT_ENVIRONMENT:true,ResizeObserver:class {observe(){}disconnect(){}}});
 const store=createBoardStore({reportId:'r'});const root=createRoot(document.getElementById('root')!);const requests:ReportWorkspaceFeedbackPost[]=[];let resolve!:(x:any)=>void;
 const send=async(req:ReportWorkspaceFeedbackPost)=>{requests.push(req);return new Promise<any>(r=>{resolve=r;});};
 const draw=(loading:boolean)=><><Tile entry={{current:widget('w1',2,loading?'loading':'ready'),lastGood:widget('w1',1)}} rendererHost={{supports:()=>true,render:w=><div>drawn {w.version}</div>}} onDisplay={store.getState().setDisplayed}/><Feedback store={store} run="run" send={send}/></>;
 await act(async()=>root.render(draw(true)));assert.deepEqual(store.getState().displayed,{w1:1});assert.ok(document.querySelector('[aria-label="Version 1 actions"]'));
 await act(async()=>{[...document.querySelectorAll('button')].find(b=>b.textContent==='Dislike')!.click();});assert.equal(requests[0].widget_versions_shown[0].version,1);
 await act(async()=>root.render(draw(false)));assert.deepEqual(store.getState().displayed,{w1:2});
 await act(async()=>{[...document.querySelectorAll('button')].find(b=>b.textContent==='Save explanation')!.click();[...document.querySelectorAll('button')].find(b=>b.textContent==='Dislike')!.click();});assert.equal(requests.length,1);
 const finish=()=>resolve({...requests[requests.length-1],feedback_id:String(requests.length),created_at:'2026-11-16T00:00:00Z'});
 await act(async()=>{finish();await tick();});assert.equal(requests[1].widget_versions_shown[0].version,1);
 await act(async()=>{finish();await tick();});assert.equal(requests[2].polarity,'cleared');assert.equal(requests[2].widget_versions_shown[0].version,1);
 await act(async()=>{finish();await tick();root.unmount();});assert.deepEqual(store.getState().displayed,{});store.dispose();dom.window.close();
});

test('moving a tile during an update saves the committed version on display',async t=>{
 t.mock.timers.enable({apis:['setTimeout']});let sent:ReportLayoutPut|undefined;
 const store=createBoardStore({reportId:'r',layoutRepository:{load:async()=>({report_version:0,layout:[]}),save:async(_,r)=>{sent=r;return {report_version:1,layout:r.layout};}}});
 store.getState().applyPart(part('widget',widget('w1',1),'v1'),'run');store.getState().applyPart(part('widget',widget('w1',2,'loading'),'v2'),'run');store.getState().setDisplayed('w1',1);
 store.getState().changeLayout([{...store.getState().layout[0],col:1}]);t.mock.timers.tick(3000);await tick();assert.equal(sent?.layout[0].widget_version,1);store.dispose();
});

test('a denied localStorage getter is visible without disabling remote saves',()=>{
 const store=createBoardStore({reportId:'r',draftStorageUnavailable:true});assert.equal(store.getState().storageFailed,true);store.dispose();
});
