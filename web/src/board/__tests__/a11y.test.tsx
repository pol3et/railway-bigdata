import '../../conversation/__tests__/dom';
import React, {act} from 'react';
import {createRoot} from 'react-dom/client';
import {JSDOM} from 'jsdom';
import test from 'node:test';
import assert from 'node:assert/strict';
import {Tile} from '../Tile';
import {createBoardStore} from '../store';
import {widget,part,progress,run,question} from './fixtures';
import {Dock} from '../../conversation/Dock';
import {hungaryAnswer} from '../../conversation/__tests__/summary-fixture';
import {StreamProvider} from '../../stream/Provider';
import {AppShellFrame} from '../../shell/AppShellFrame';
import {QueryClient} from '@tanstack/react-query';

async function mount(fn:(host:HTMLElement,render:(node:React.ReactNode)=>Promise<void>)=>Promise<void>){
 const dom=new JSDOM('<div id="root"></div>',{url:'https://a11y.test',pretendToBeVisual:true});
 const saved=Object.getOwnPropertyDescriptors(globalThis);
 const globals={window:dom.window,document:dom.window.document,HTMLElement:dom.window.HTMLElement,HTMLInputElement:dom.window.HTMLInputElement,
  Element:dom.window.Element,Node:dom.window.Node,NodeFilter:dom.window.NodeFilter,CustomEvent:dom.window.CustomEvent,
  MutationObserver:dom.window.MutationObserver,getComputedStyle:dom.window.getComputedStyle,IS_REACT_ACT_ENVIRONMENT:true,
  requestAnimationFrame:(f:()=>void)=>setTimeout(f,0),cancelAnimationFrame:clearTimeout,
  fetch:async()=>new Response(JSON.stringify({items:[],next_cursor:null}))};
 Object.assign(globalThis,globals);const host=document.getElementById('root')!,root=createRoot(host);
 try{await fn(host,async node=>{await act(async()=>root.render(node));});}
 finally{await act(async()=>root.unmount());dom.window.close();for(const k of Object.keys(globals)){if(saved[k])Object.defineProperty(globalThis,k,saved[k]);else Reflect.deleteProperty(globalThis,k);}}
}
async function key(target:Element,key:string,options:KeyboardEventInit={}){
 const event=new window.KeyboardEvent('keydown',{key,bubbles:true,cancelable:true,...options});
 await act(async()=>{target.dispatchEvent(event);});return event;
}
function setup(){
 const saves:any[]=[];const s=createBoardStore({reportId:'keyboard',layoutRepository:{load:async()=>({report_version:1,layout:[]}),save:async(_id,r)=>{saves.push(r);return {report_version:2,layout:r.layout};}}});
 const w=widget();s.getState().applyWidget(w);s.setState({reportVersion:1,layout:[{item_id:'w1',widget_version:1,col:0,row:0,width:6,height:5,breakpoint:'desktop'}]});
 return {s,saves,w};
}

test('P9 keyboard script previews then saves once through changeLayout and announces coordinates',async()=>{
 const {s,saves,w}=setup();
 try{await mount(async(host,render)=>{
  await render(<Tile entry={{current:w}} store={s}/>);const handle=host.querySelector<HTMLElement>('.tile-drag')!;
  handle.focus();assert.ok(document.activeElement===handle,'grip is keyboard focusable');
  await key(handle,'Enter');await key(handle,'ArrowRight');await key(handle,'ArrowRight');await key(handle,'ArrowDown',{shiftKey:true});
  assert.equal(s.getState().layout[0].col,2);assert.equal(s.getState().layout[0].height,6);assert.equal(saves.length,0,'preview does not save');
  await key(handle,'Enter');await act(async()=>new Promise(resolve=>setTimeout(resolve,10)));
  assert.equal(saves.length,1);assert.equal(saves[0].layout[0].col,2);assert.equal(saves[0].layout[0].height,6);
  assert.match(host.querySelector('[aria-live="polite"]')!.textContent!,/row 1, column 3/);
  assert.match(host.querySelector('[aria-live="polite"]')!.textContent!,/height 6/);assert.ok(document.activeElement===handle);
 });}finally{s.dispose();}
});

test('P9 Escape and lost focus cancel unsaved changes; bounds and active-run locks hold',async()=>{
 const {s,saves,w}=setup();const before=structuredClone(s.getState().layout);
 try{await mount(async(host,render)=>{
  await render(<Tile entry={{current:w}} store={s}/>);const handle=host.querySelector<HTMLElement>('.tile-drag')!;
  await key(handle,'Enter');await key(handle,'ArrowLeft');await key(handle,'ArrowUp');assert.deepEqual(s.getState().layout,before);
  for(let i=0;i<15;i++)await key(handle,'ArrowRight');assert.equal(s.getState().layout[0].col,6);
  await key(handle,'Escape');assert.deepEqual(s.getState().layout,before);assert.equal(saves.length,0);
  handle.focus();await key(handle,'Enter');await key(handle,'ArrowDown');await act(async()=>host.querySelector<HTMLButtonElement>('.tile-menu-trigger')!.focus());
  assert.deepEqual(s.getState().layout,before);
  await act(async()=>s.setState({activeRuns:{r:true}}));await key(handle,'Enter');await key(handle,'ArrowRight');await key(handle,'Enter');
  assert.deepEqual(s.getState().layout,before);assert.equal(saves.length,0);
 });}finally{s.dispose();}
});

test('P9 resize respects minimums, moves neighbours without overlaps, and stale edits never overwrite a newer layout',async()=>{
 const {s,w}=setup();const other=widget('w2');s.getState().applyWidget(other);
 s.setState({layout:[s.getState().layout[0],{...s.getState().layout[0],item_id:'w2',row:5}]});
 try{await mount(async(host,render)=>{
  await render(<Tile entry={{current:w}} store={s}/>);const handle=host.querySelector<HTMLElement>('.tile-drag')!;
  await key(handle,'Enter');await key(handle,'ArrowDown',{shiftKey:true});
  assert.ok(s.getState().layout[1].row>=6,'neighbour moves below the enlarged tile');
  for(let i=0;i<10;i++){await key(handle,'ArrowUp',{shiftKey:true});await key(handle,'ArrowLeft',{shiftKey:true});}
  assert.equal(s.getState().layout[0].height,5);assert.equal(s.getState().layout[0].width,4);
  const newer=s.getState().layout.map(i=>({...i,row:i.row+10}));await act(async()=>s.setState({layout:newer}));
  await key(handle,'Escape');assert.deepEqual(s.getState().layout,newer);
 });}finally{s.dispose();}
});

test('keyboard layout remains locked for an input-waiting slot after activeRuns becomes idle',async()=>{
 const {s,saves,w}=setup();s.setState({slots:{waiting:{runId:'r',label:'Choose a period',elapsedMs:500,status:'waiting'}},activeRuns:{r:false}});
 try{await mount(async(host,render)=>{
  await render(<Tile entry={{current:w}} store={s}/>);const handle=host.querySelector<HTMLElement>('.tile-drag')!;
  await key(handle,'Enter');await key(handle,'ArrowRight');await key(handle,'Enter');
  assert.equal(s.getState().layout[0].col,0);assert.equal(saves.length,0);
 });}finally{s.dispose();}
});

test('P9 tile menu provides Move up/down single-click alternatives',async()=>{
 const {s,w}=setup();s.getState().applyWidget(widget('w2'));
 try{await mount(async(host,render)=>{
  await render(<Tile entry={{current:w}} store={s}/>);
  const buttons=[...host.querySelectorAll('button')];const down=buttons.find(b=>b.textContent==='Move down');assert.ok(down);
  await act(async()=>down.click());const ordered=[...s.getState().layout].sort((a,b)=>a.row-b.row||a.col-b.col);assert.equal(ordered.at(-1)?.item_id,'w1');
 });}finally{s.dispose();}
});

test('P9 empty chart symbol containers are silent and become accessible when populated',async()=>{
 const {s,w}=setup();try{await mount(async(host,render)=>{
  await render(<Tile entry={{current:w}} store={s} rendererHost={{supports:()=>true,render:()=> <svg aria-label="Chart"><g role="graphics-symbol" data-empty=""/><g role="graphics-symbol" aria-label="100 passengers"><circle r="4"/></g></svg>}}/>);
  const empty=host.querySelector('[data-empty]')!;assert.equal(empty.getAttribute('aria-hidden'),'true');
  assert.equal(host.querySelector('[aria-label="100 passengers"]')!.getAttribute('aria-hidden'),null);
  await act(async()=>{empty.append(document.createElementNS('http://www.w3.org/2000/svg','circle'));});
  assert.equal(empty.getAttribute('aria-hidden'),null);
 });}finally{s.dispose();}
});

test('P9 dock coalesces progress with a fake clock, completes once, cancels stale timers and stays silent on replay',async t=>{
 const s=createBoardStore({reportId:'live'});
 try{await mount(async(host,render)=>{
  await render(<Dock store={s}/>);t.mock.timers.enable({apis:['setTimeout','Date'],now:10000});const live=()=>host.querySelector<HTMLElement>('[role="status"]')!;
  const changes:{at:number;text:string}[]=[];const observer=new MutationObserver(()=>changes.push({at:Date.now(),text:live().textContent!}));
  observer.observe(live(),{childList:true,subtree:true,characterData:true});
  for(let i=0;i<8;i++){
   await act(async()=>s.getState().applyPart(part('progress',{...progress,label:`Step ${i}`,elapsedMs:i*250},'step',i+1),'r'));
   await act(async()=>t.mock.timers.tick(250));
  }
  assert.equal(host.querySelectorAll('[role="status"],[aria-live="polite"]').length,1,'only one polite surface in dock');
  assert.ok(changes.length>=1);for(let i=1;i<changes.length;i++)assert.ok(changes[i].at-changes[i-1].at>=2000,JSON.stringify(changes));
  await act(async()=>s.getState().applyPart(part('progress',{...progress,label:'Queued step'},'step',20),'r'));
  await act(async()=>s.getState().applyPart(part('answer',hungaryAnswer()),'r'));
  assert.match(live().textContent!,/^Answer ready\. For Hungary, rail passengers was 145,500\.125 thousand passengers in 2014\./);
  const complete=live().textContent;
  await act(async()=>s.getState().applyPart(part('run',run),'r'));await act(async()=>t.mock.timers.tick(5000));
  assert.equal(live().textContent,complete);assert.equal(changes.filter(c=>c.text.startsWith('Answer ready')).length,1);
  observer.disconnect();await render(<Dock key="reopened" store={s}/>);assert.equal(live().textContent,'');
 });}finally{s.dispose();}
});

test('P9 no empty alerts at rest, including the stream provider',async()=>{
 const s=createBoardStore({reportId:'rest'});try{await mount(async(host,render)=>{
  await render(<StreamProvider><Dock store={s}/></StreamProvider>);
  assert.deepEqual([...host.querySelectorAll('[role="alert"]')].filter(el=>!el.textContent?.trim()),[]);
 });}finally{s.dispose();}
});

test('a live clarification clears queued progress and announces the question once',async t=>{
 const s=createBoardStore({reportId:'question-live'});
 try{await mount(async(host,render)=>{
  await render(<Dock store={s}/>);t.mock.timers.enable({apis:['setTimeout','Date'],now:10000});
  const live=()=>host.querySelector<HTMLElement>('[role="status"]')!;
  await act(async()=>s.getState().applyPart(part('progress',progress),'r'));
  await act(async()=>t.mock.timers.tick(250));
  await act(async()=>s.getState().applyPart(part('progress',{...progress,label:'Queued lookup'},'progress',2),'r'));
  await act(async()=>s.getState().applyPart(part('question',question),'r'));
  assert.equal(live().textContent,`Waiting: ${question.text}`);
  await act(async()=>s.getState().applyPart(part('run',{...run,status:'needs_input'}),'r'));
  await act(async()=>t.mock.timers.tick(5000));
  assert.equal(live().textContent,`Waiting: ${question.text}`);assert.equal(s.getState().activeRuns.r,false);
  assert.equal(host.querySelectorAll('.question-card').length,1);assert.equal(host.querySelector('.working-line-runner'),null);
 });}finally{s.dispose();}
});

test('P9 ? opens actual shortcuts, Escape restores focus, editable and IME input are untouched',async()=>{
 await mount(async(host,render)=>{
  const queryClient=new QueryClient({defaultOptions:{queries:{gcTime:Infinity,retry:false}}});
  await render(<AppShellFrame pathname="/" navigate={()=>{}} queryClient={queryClient}><main><h1>Start</h1><button id="origin">Origin</button><textarea id="question" aria-label="Question"/></main></AppShellFrame>);
  const origin=host.querySelector<HTMLButtonElement>('#origin')!;origin.focus();await key(origin,'?');
  const dialog=document.querySelector('[role="dialog"]');assert.ok(dialog);assert.match(dialog.textContent!,/Ctrl\/⌘ Z/);assert.match(dialog.textContent!,/Ctrl\/⌘ Shift Z/);
  assert.match(dialog.textContent!,/Shift\+arrows/);assert.match(dialog.textContent!,/Focus.*question|Focus.*composer/i);
  await key(document.activeElement!,'Escape');await act(async()=>new Promise(resolve=>setTimeout(resolve,10)));assert.equal(document.querySelector('[role="dialog"]'),null);assert.ok(document.activeElement===origin);
  const field=host.querySelector<HTMLTextAreaElement>('textarea')!;field.focus();assert.equal((await key(field,'?')).defaultPrevented,false);
  assert.equal(document.querySelector('[role="dialog"]'),null);await key(origin,'?',{isComposing:true});assert.equal(document.querySelector('[role="dialog"]'),null);
  origin.focus();await key(origin,'/');assert.ok(document.activeElement===field);
 });
});
