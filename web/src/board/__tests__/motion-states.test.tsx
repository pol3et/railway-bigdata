import React, {act} from 'react';
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {renderToStaticMarkup} from 'react-dom/server';
import {createRoot} from 'react-dom/client';
import {JSDOM} from 'jsdom';
import {Board, SlotSkeleton} from '../Board';
import {createBoardStore} from '../store';
import {WorkspaceProvider, WorkspaceRoute, type WorkspaceServices} from '../WorkspaceProvider';
import {Dock} from '../../conversation/Dock';
import {part, progress, widget, answer, run} from './fixtures';

test('only newly received turns and widgets are eligible for entry, never hydrated replay', () => {
  for (const origin of ['live','replay'] as const) {
    const store = createBoardStore({reportId:origin});
    const apply = store.getState().applyPart as (p:any,r:string,o:string)=>void;
    apply(part('progress',progress),'run',origin);
    apply(part('widget',widget()),'run',origin);
    apply(part('answer',answer()),'run',origin);
    apply(part('run',run),'run',origin);
    const dom = new JSDOM(renderToStaticMarkup(<Dock store={store}/>));
    assert.equal(dom.window.document.querySelector('.conversation-turn')?.hasAttribute('data-live'),origin==='live');
    assert.equal((store.getState() as any).liveWidgets?.w1,origin==='live'?1:undefined);
    store.dispose(); dom.window.close();
  }
});

test('slot skeleton uses the replacement preset, real step and the five second threshold', () => {
  for (const preset of ['line','bar','table','key_number','source_comparison'] as const) {
    const store = createBoardStore({reportId:preset});
    const previous=widget('old'); previous.slotId='old-slot'; previous.spec!.view.preset=preset;
    store.getState().applyWidget(previous);
    const step={...progress,placement:{mode:'replace' as const,anchorWidgetId:'old'}};
    store.getState().applyPart(part('progress',step),'run');
    const doc=()=>new JSDOM(renderToStaticMarkup(<Board store={store}/>)).window.document;
    let document=doc();
    assert.ok(document.querySelector(`.slot [data-skeleton="${preset}"]`),`${preset} geometry is visible`);
    assert.match(document.querySelector('.slot')!.textContent!,/Reading the annual table/);
    assert.equal(document.querySelector('.slot time'),null,'elapsed hidden for short work');
    store.getState().applyPart(part('progress',{...step,elapsedMs:5100},'progress',2),'run');
    document=doc(); assert.match(document.querySelector('.slot time')!.textContent!,/5 s/);
    store.dispose();
  }
  const store=createBoardStore({reportId:'unknown'});
  store.getState().applyPart(part('progress',progress),'run');
  const doc=new JSDOM(renderToStaticMarkup(<Board store={store}/>)).window.document;
  assert.ok(doc.querySelector('.slot [data-skeleton="line"]'),'unknown preset uses chart shape');
  store.dispose();
});

test('report opening shows header tile and turn skeleton, then Retry calls the loader again', async () => {
  const dom=new JSDOM('<div id="root"></div>',{url:'https://example.org',pretendToBeVisual:true});
  Object.assign(globalThis,{window:dom.window,document:dom.window.document,HTMLElement:dom.window.HTMLElement,
    Element:dom.window.Element,Node:dom.window.Node,IS_REACT_ACT_ENVIRONMENT:true,
    requestAnimationFrame:dom.window.requestAnimationFrame.bind(dom.window),cancelAnimationFrame:dom.window.cancelAnimationFrame.bind(dom.window),
    ResizeObserver:class {observe(){} unobserve(){} disconnect(){}}});
  let reject!:(e:Error)=>void,resolve!:(v:any)=>void,calls=0;
  const services:WorkspaceServices={readOnly:true,rendererHost:{supports:()=>true,render:()=>null},
    layoutRepository:{load:async()=>({report_version:0,layout:[]}),save:async()=>({report_version:0,layout:[]})},
    startReport:async()=>'',loadReport:()=>{calls++;return new Promise((yes,no)=>{resolve=yes;reject=no;});}};
  const root=createRoot(document.getElementById('root')!);
  try {
    await act(async()=>root.render(<WorkspaceProvider value={services}><WorkspaceRoute reportId="retry"/></WorkspaceProvider>));
    await act(async()=>{await new Promise(r=>setTimeout(r,180));});
    for(const name of ['header','tile','turn'])assert.ok(document.querySelector(`[data-skeleton="${name}"]`),name);
    await act(async()=>reject(Error('offline')));
    const retry=[...document.querySelectorAll('button')].find(b=>b.textContent==='Retry');
    assert.ok(retry,'failed report offers Retry');
    await act(async()=>retry.click()); assert.equal(calls,2);
    await act(async()=>resolve({title:'Recovered report',parts:[]}));
    await act(async()=>{await new Promise(r=>setTimeout(r,450));});
    assert.match(document.body.textContent!,/Recovered report/);
    assert.equal(document.querySelector('[data-skeleton="header"]'),null);
  } finally {await act(async()=>root.unmount());dom.window.close();}
});

test('no blanket conversation child mount animation remains', () => {
  const css=readFileSync(new URL('../../design/shell.css',import.meta.url),'utf8');
  assert.doesNotMatch(css,/\.conversation-turn\s*>\s*\*\s*\{[^}]*animation\s*:/);
  assert.match(css,/\.conversation-turn\[data-live\]/);
});

test('a quiet running step still reveals elapsed time at five seconds without completing stations', async t => {
  const dom=new JSDOM('<div id="root"></div>');
  Object.assign(globalThis,{window:dom.window,document:dom.window.document,IS_REACT_ACT_ENVIRONMENT:true});
  t.mock.timers.enable({apis:['setInterval','Date'],now:0});
  const root=createRoot(document.getElementById('root')!);
  try {
    await act(async()=>root.render(<SlotSkeleton label="Reading source" elapsedMs={0} waiting={false} steps={[{id:'read',label:'Reading source',status:'running'}]}/>));
    await act(async()=>t.mock.timers.tick(4999));assert.equal(document.querySelector('time'),null);
    await act(async()=>t.mock.timers.tick(1001));assert.match(document.querySelector('time')?.textContent??'',/6 s/);
    assert.equal(document.querySelectorAll('[data-station][data-state=done]').length,0);
  } finally {await act(async()=>root.unmount());dom.window.close();}
});

test('a run without a preset or slot id reserves an unknown chart until its first widget', () => {
  const store=createBoardStore({reportId:'early'});
  store.getState().applyPart(part('progress',{...progress,slotId:null}),'run');
  assert.equal(Object.keys(store.getState().slots).length,1);
  store.getState().applyPart(part('widget',widget()),'run');
  assert.equal(Object.keys(store.getState().slots).length,0);
  store.getState().applyPart(part('progress',{...progress,slotId:null},'later',2),'run');
  assert.equal(Object.keys(store.getState().slots).length,0,'later steps cannot leave a phantom pending tile');
  store.dispose();
});

test('a concrete slot replaces the early placeholder rather than showing two pending tiles', () => {
  const store=createBoardStore({reportId:'slot-upgrade'});
  store.getState().applyPart(part('progress',{...progress,slotId:null}),'run');
  store.getState().applyPart(part('progress',progress,'render',2),'run');
  assert.equal(Object.keys(store.getState().slots).length,1);
  store.getState().applyPart(part('progress',{...progress,slotId:null},'cite',3),'run');
  assert.equal(Object.keys(store.getState().slots).length,1);
  store.dispose();
});
