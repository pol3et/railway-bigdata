import React, { act } from 'react';
import { test, type TestContext } from 'node:test';
import assert from 'node:assert/strict';
import { createRoot } from 'react-dom/client';
import { JSDOM } from 'jsdom';
import { Workspace } from '../Workspace';
import { createBoardStore } from '../store';
import { historyFixture, historyWidget } from './history-fixture';
import { part } from './fixtures';
import { ReportError } from '../../reports/repository';

async function setup(t:TestContext, fixture=historyFixture()) {
  const dom=new JSDOM('<div id="root"></div>',{url:'https://history.test',pretendToBeVisual:true});
  Object.assign(globalThis,{window:dom.window,document:dom.window.document,HTMLElement:dom.window.HTMLElement,
    Element:dom.window.Element,Node:dom.window.Node,ResizeObserver:class{observe(){}unobserve(){}disconnect(){}},
    requestAnimationFrame:dom.window.requestAnimationFrame.bind(dom.window),cancelAnimationFrame:dom.window.cancelAnimationFrame.bind(dom.window),IS_REACT_ACT_ENVIRONMENT:true});
  Object.defineProperty(window,'matchMedia',{value:()=>({matches:false,addEventListener(){},removeEventListener(){}})});
  t.mock.timers.enable({apis:['setTimeout']});
  const store=createBoardStore({reportId:'history',layoutRepository:fixture.layout,historyRepository:fixture.history});
  if(fixture.snapshot().widgets.length)store.getState().applyPart(part('widget',historyWidget(),'w:1'),'run');
  await store.getState().loadLayout();
  const root=createRoot(document.getElementById('root')!);
  await act(async()=>root.render(<Workspace store={store}/>));
  t.after(async()=>{store.dispose();await act(async()=>root.unmount());dom.window.close();});
  const tick=async(ms:number)=>act(async()=>{t.mock.timers.tick(ms);});
  const button=(label:string)=>[...document.querySelectorAll('button')].find(b=>b.getAttribute('aria-label')===label||b.textContent===label);
  const click=async(label:string)=>{const target=button(label);assert.ok(target,`Missing ${label} control`);await act(async()=>target.click());};
  const key=async(key:string,options:KeyboardEventInit={},target:EventTarget=document)=>act(async()=>target.dispatchEvent(new dom.window.KeyboardEvent('keydown',{key,bubbles:true,cancelable:true,...options})));
  const remove=async()=>{await click('Widget menu');await click('Remove from report');await tick(160);};
  return {fixture,store,root,dom,tick,button,click,key,remove};
}

test('P4.1 menu removes with tile-exit; eight-second toast Undo restores the saved position',async t=>{
  const f=await setup(t);const before=structuredClone(f.store.getState().layout);
  await f.click('Widget menu');await f.click('Remove from report');
  assert.ok(document.querySelector('[data-motion="tile-exit"]'));
  await f.tick(160);assert.equal(document.querySelectorAll('[data-widget-id]').length,0);
  assert.match(document.querySelector('.history-toast')!.textContent!,/Removed 'Rail passengers'\. Undo/);
  await f.click('Undo');assert.deepEqual(f.store.getState().layout,before);
  await f.remove();await f.tick(7999);assert.ok(f.button('Undo'));await f.tick(1);assert.equal(f.button('Undo'),undefined);
  assert.equal(f.fixture.snapshot().layout.length,0);
});

test('P4.2 Back/Forward and shortcuts traverse add resize remove; typing keeps native undo',async t=>{
  const f=await setup(t);
  await act(async()=>f.store.getState().changeLayout([{...f.store.getState().layout[0],height:7}]));await f.tick(3000);
  await f.remove();await f.click('Back');assert.equal(f.store.getState().layout[0].height,7);
  await f.key('z',{ctrlKey:true});assert.equal(f.store.getState().layout[0].height,4);
  await f.key('z',{metaKey:true});assert.equal(f.store.getState().layout.length,0);
  await f.key('z',{metaKey:true,shiftKey:true});assert.equal(f.store.getState().layout[0].height,4);
  await f.click('Forward');assert.equal(f.store.getState().layout[0].height,7);
  const writes=f.fixture.calls.length;const textarea=document.createElement('textarea');document.body.append(textarea);
  await f.key('z',{ctrlKey:true},textarea);assert.equal(f.fixture.calls.length,writes);
  const editable=document.createElement('div');editable.setAttribute('contenteditable','true');document.body.append(editable);
  await f.key('z',{metaKey:true},editable);assert.equal(f.fixture.calls.length,writes);
  await act(async()=>f.store.getState().changeLayout([{...f.store.getState().layout[0],height:8}]));
  assert.equal(f.button('Forward')!.disabled,true);await f.tick(3000);
  assert.equal(f.fixture.versions().redo_to,null);
});

test('P4.3 newest-first actor notes; preview is read-only, exit does not write, restore writes',async t=>{
  const f=await setup(t);await f.remove();await f.click('Report versions');
  const rows=[...document.querySelectorAll<HTMLButtonElement>('[data-history-version]')];
  assert.deepEqual(rows.map(r=>Number(r.dataset.historyVersion)),[2,1]);
  assert.match(rows[0].textContent!,/Removed Rail passengers/);assert.ok(rows[0].querySelector('[aria-label="Person"]'));
  assert.ok(rows[1].querySelector('[aria-label="Assistant"]'));assert.ok(rows[1].querySelector('time'));
  const writes=f.fixture.calls.length;await act(async()=>rows[1].click());
  assert.match(document.body.textContent!,/Viewing v1/);assert.equal(document.querySelectorAll('[data-widget-id]').length,1);
  assert.equal(f.button('Remove from report')!.disabled,true);
  await f.click('Back to latest');assert.equal(f.fixture.calls.length,writes);assert.equal(f.store.getState().layout.length,0);
  await f.click('Report versions');await act(async()=>document.querySelector<HTMLButtonElement>('[data-history-version="1"]')!.click());
  await f.click('Restore this version');assert.equal(f.fixture.snapshot().report_version,3);assert.equal(f.store.getState().layout.length,1);
  assert.equal(document.querySelectorAll('[data-history-version]').length,2,'restores move the pointer, not a duplicate menu row');
});

test('P4.4 active run disables history and removal with the specified tooltip',async t=>{
  const f=await setup(t);await act(async()=>f.store.setState({activeRuns:{run:true}}));
  for(const label of ['Back','Forward','Report versions']){
    assert.ok(f.button(label),`Missing ${label}`);assert.equal(f.button(label)!.disabled,true);
    assert.equal(f.button(label)!.title,'Available when the answer finishes');
  }
  await f.key('z',{ctrlKey:true});assert.equal(f.fixture.calls.length,0);
  await f.click('Widget menu');assert.equal(f.button('Remove from report')!.disabled,true);
});

test('P4.5 board-owned conversation link restores the newest containing version',async t=>{
  const f=await setup(t);await f.remove();
  const {WidgetLink}=await import('../WidgetLink');
  await act(async()=>f.root.render(<><Workspace store={f.store}/><WidgetLink store={f.store} widgetId="w1" title="Rail passengers"/></>));
  await f.click('Removed from the board · Restore');assert.equal(f.store.getState().layout.length,1);
  assert.equal(f.fixture.calls.at(-1)!.body.to_version,1);
});

test('P4.6 Back announces the destination note politely; keyboard swaps do not animate',async t=>{
  const f=await setup(t);await f.remove();await f.key('z',{ctrlKey:true});
  assert.equal(document.querySelector('.history-announcement[aria-live="polite"]')?.textContent,'Back to version 1: Added Rail passengers');
  assert.equal(document.querySelector('[data-motion="step-back"]'),null);
  await f.click('Forward');assert.ok(document.querySelector('[data-motion="step-forward"]'));
});

test('Delete is scoped to focused tile header; reduced motion skips the exit delay',async t=>{
  const f=await setup(t);const header=document.querySelector<HTMLElement>('.tile-header')!;
  assert.equal(header.tabIndex,0);
  await f.key('Delete',{},document.querySelector('.tile-menu-trigger')!);assert.equal(f.fixture.calls.length,0);
  Object.defineProperty(window,'matchMedia',{configurable:true,value:()=>({matches:true})});
  await f.key('Delete',{},header);assert.equal(f.store.getState().layout.length,0);
});

test('layout changes within three seconds coalesce; removal flushes the pending layout first',async t=>{
  const f=await setup(t);
  await act(async()=>f.store.getState().changeLayout([{...f.store.getState().layout[0],height:6}]));await f.tick(2000);
  assert.equal(f.fixture.calls.length,0);
  await act(async()=>f.store.getState().changeLayout([{...f.store.getState().layout[0],height:7}]));await f.tick(2999);
  assert.equal(f.fixture.calls.length,0);await f.remove();
  assert.deepEqual(f.fixture.calls.map(c=>c.kind),['layout','remove']);
  await f.click('Back');assert.equal(f.store.getState().layout[0].height,7);
});

test('stale expected_head keeps the board and offers Use theirs / Keep mine',async t=>{
  const f=await setup(t);f.fixture.add();await f.remove();
  assert.equal(f.store.getState().layout.length,1);
  assert.match(document.body.textContent!,/This report changed in another tab\./);
  await f.click('Keep mine');assert.equal(f.fixture.snapshot().layout.length,0);
  assert.equal(f.fixture.calls.at(-1)!.body.expected_head,2);
});

test('reload uses authoritative pins and never resurrects removed conversation widgets',async t=>{
  const f=await setup(t);await f.remove();
  const reopened=createBoardStore({reportId:'history',layoutRepository:f.fixture.layout,historyRepository:f.fixture.history});
  reopened.getState().applyPart(part('widget',historyWidget(),'w:1'),'run');
  await reopened.getState().loadLayout();
  assert.equal(reopened.getState().layout.length,0);assert.equal(Object.keys(reopened.getState().parts).length,1);reopened.dispose();
});

test('failed removal retains the tile; retry reuses its request id',async t=>{
  const fixture=historyFixture(),real=fixture.history.removeWidget;let fail=true;const ids:string[]=[];
  fixture.history.removeWidget=async(...args)=>{ids.push(args[2].client_request_id);if(fail){fail=false;throw new ReportError(503);}return real(...args);};
  const f=await setup(t,fixture);await f.remove();assert.equal(f.store.getState().layout.length,1);
  assert.match(document.body.textContent!,/could not be saved/);await f.click('Retry');await f.tick(160);
  assert.equal(f.store.getState().layout.length,0);assert.equal(ids[0],ids[1]);
});
