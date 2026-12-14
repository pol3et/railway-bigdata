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
  Object.defineProperty(window,'matchMedia',{configurable:true,value:()=>({matches:false,addEventListener(){},removeEventListener(){}})});
  t.mock.method(window,'confirm',()=>true);
  t.mock.timers.enable({apis:['setTimeout']});
  const store=createBoardStore({reportId:'history',layoutRepository:fixture.layout,historyRepository:fixture.history});
  if(fixture.snapshot().widgets.length)store.getState().applyPart(part('widget',historyWidget(),'w:1'),'run');
  await store.getState().loadLayout();
  const root=createRoot(document.getElementById('root')!);
  await act(async()=>root.render(<Workspace store={store}/>));
  t.after(async()=>{store.dispose();await act(async()=>root.unmount());dom.window.close();});
  const tick=async(ms:number)=>act(async()=>{t.mock.timers.tick(ms);});
  const button=(label:string)=>[...document.querySelectorAll('button')].find(b=>b.getAttribute('aria-label')===label||b.textContent===label||(label==='Report versions'&&/^Report versions: (Version \d+|No changes yet|Initial report|Loading history…|History unavailable)$/.test(b.getAttribute('aria-label')??'')));
  const click=async(label:string)=>{const target=button(label);assert.ok(target,`Missing ${label} control`);await act(async()=>target.click());};
  const key=async(key:string,options:KeyboardEventInit={},target:EventTarget=document)=>act(async()=>target.dispatchEvent(new dom.window.KeyboardEvent('keydown',{key,bubbles:true,cancelable:true,...options})));
  const remove=async()=>{await click('Widget menu');await click('Remove from report');await tick(160);};
  return {fixture,store,root,dom,tick,button,click,key,remove};
}

test('P7 cancel removal leaves the saved report unchanged',async t=>{
  const f=await setup(t);let preview='';
  t.mock.method(window,'confirm',(message?:string)=>{preview=message??'';return false;});
  await f.remove();
  assert.match(preview,/Rail passengers/);assert.match(preview,/previous report versions remain/);
  assert.equal(f.fixture.calls.length,0);assert.equal(f.store.getState().layout.length,1);
});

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
  assert.match(document.body.textContent!,/Viewing version 1/);assert.equal(document.querySelectorAll('[data-widget-id]').length,1);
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

test('P4.5b the chat answer chip for a removed widget offers Restore through board history',async t=>{
  const f=await setup(t);await f.remove();
  const {BoardHistoryContext}=await import('../WidgetLink');
  const {Answer}=await import('../../conversation/cards/Answer');
  const {chatFixture}=await import('../../conversation/__tests__/fixture');
  const chat=chatFixture(),answer={...chat.answer,widgetRefs:[{widgetId:'w1',version:1}]};
  await act(async()=>f.root.render(<BoardHistoryContext.Provider value={f.store}><Workspace store={f.store}/><Answer answer={answer} bindings={chat.bindings} onWidget={()=>{}} widgetTitle={()=>'Rail passengers'}/></BoardHistoryContext.Provider>));
  assert.ok(f.button('Removed from the board · Restore'),'removed widget chip offers Restore');
  await f.click('Removed from the board · Restore');assert.equal(f.store.getState().layout.length,1);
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

test('Back flushes the pending resize and undoes that resize, not the preceding add',async t=>{
  const f=await setup(t);
  await act(async()=>f.store.getState().changeLayout([{...f.store.getState().layout[0],height:8}]));
  await f.click('Back');
  assert.equal(f.store.getState().layout[0].height,4);
  assert.deepEqual(f.fixture.calls.map(c=>c.kind),['layout','restore']);
  assert.equal(f.fixture.calls[1].body.to_version,1);
});

test('a late preview cannot overwrite a newer preview or Back to latest',async t=>{
  const fixture=historyFixture(),resized=fixture.snapshot();resized.layout[0].height=7;fixture.commit(resized,'control','Rearranged','layout');
  const f=await setup(t,fixture);await f.remove();const read=f.fixture.history.preview;
  let resolve!:(value:any)=>void;f.fixture.history.preview=async(id,v)=>v===1?new Promise(r=>{resolve=r;}):read(id,v);
  // v1 has not been fetched: the mounted head was v2.
  let pending!:Promise<void>;await act(async()=>{pending=f.store.getState().previewReport(1);});
  await act(async()=>f.store.getState().backToLatest());
  await act(async()=>{resolve(await read('history',1));await pending;});
  assert.equal(f.store.getState().historyPreview,null);assert.equal(f.store.getState().layout.length,0);
  assert.equal(f.store.getState().historyLoading,false);
});

test('failed Back to latest keeps preview locked until a successful retry',async t=>{
  const f=await setup(t);await f.remove();await act(async()=>f.store.getState().previewReport(1));
  const list=f.fixture.history.versions;f.fixture.history.versions=async()=>{throw new ReportError(503);};
  await f.click('Back to latest');
  assert.equal(f.store.getState().historyPreview,1,'do not expose an old snapshot as the editable head');
  assert.equal(f.button('Remove from report')!.disabled,true);
  f.fixture.history.versions=list;await f.click('Back to latest');assert.equal(f.store.getState().layout.length,0);
});

test('Use theirs discards a conflicting local resize and reloads the exact remote board',async t=>{
  const f=await setup(t);const winner=f.fixture.snapshot();winner.layout[0].height=9;f.fixture.commit(winner,'control','Rearranged','layout');
  await act(async()=>f.store.getState().changeLayout([{...f.store.getState().layout[0],height:7}]));await f.tick(3000);
  await f.click('Use theirs');assert.equal(f.store.getState().layout[0].height,9);assert.equal(f.store.getState().saveState,'saved');
  await f.tick(10000);assert.equal(f.fixture.calls.length,1);
});

test('undo restores widget content pins and a reopen keeps the history pointer',async t=>{
  const fixture=historyFixture();const board=fixture.snapshot();board.widgets[0].version=2;board.widgets[0].spec!.version=2;
  board.widgets[0].spec!.title='Updated passengers';board.layout[0].widget_version=2;
  fixture.commit(board,'chat','Updated Rail passengers','assistant_edit');const f=await setup(t,fixture);
  await f.click('Back');assert.equal(f.store.getState().widgets.w1.current.version,1);
  assert.equal(f.store.getState().widgets.w1.current.spec!.title,'Rail passengers');
  const reopened=createBoardStore({reportId:'history',layoutRepository:fixture.layout,historyRepository:fixture.history});
  await reopened.getState().loadLayout();assert.equal(reopened.getState().historySelected,1);
  assert.equal(reopened.getState().widgets.w1.current.version,1);assert.equal(reopened.getState().history!.redo_to,2);reopened.dispose();
});

test('an ambiguous restore retry replays the original request and target',async t=>{
  const fixture=historyFixture(),restore=fixture.history.restore;let reply:any,first:any;
  fixture.history.restore=async(id,body)=>{
    if(!reply){reply=await restore(id,body);first=body;throw new ReportError(504);}
    assert.deepEqual(body,first);return reply;
  };
  const f=await setup(t,fixture);await f.click('Back');assert.equal(f.store.getState().layout.length,1);
  await f.click('Retry');assert.equal(f.store.getState().layout.length,0);assert.equal(f.fixture.snapshot().report_version,2);
});

test('preview flushes a local layout draft without losing the requested preview to its refresh',async t=>{
  const f=await setup(t);await act(async()=>f.store.getState().changeLayout([{...f.store.getState().layout[0],height:7}]));
  await act(async()=>f.store.getState().previewReport(1));
  assert.equal(f.fixture.snapshot().layout[0].height,7);assert.equal(f.store.getState().historyPreview,1);
  assert.equal(f.store.getState().layout[0].height,4);
  await f.click('Back to latest');assert.equal(f.store.getState().layout[0].height,7);
});

test('history read failure cannot resurrect a removed widget from conversation replay',async()=>{
  const fixture=historyFixture();await fixture.history.removeWidget('history','w1',{client_request_id:'remove',expected_head:1});
  fixture.history.preview=async()=>{throw new ReportError(503);};
  const store=createBoardStore({reportId:'history',layoutRepository:fixture.layout,historyRepository:fixture.history});
  store.getState().applyPart(part('widget',historyWidget(),'w:1'),'run');
  await store.getState().loadLayout();assert.equal(store.getState().layout.length,0);store.dispose();
});

test('incoming content updates keep an open preview pinned while conversation records advance',async t=>{
  const fixture=historyFixture(),later=fixture.snapshot();later.layout[0].height=7;fixture.commit(later,'control','Rearranged','layout');
  const f=await setup(t,fixture);await act(async()=>f.store.getState().previewReport(1));
  await act(async()=>f.store.getState().applyPart(part('widget',{...historyWidget(),version:3},'w:3',3),'next-run'));
  assert.equal(f.store.getState().widgets.w1.current.version,1);
  assert.equal(f.store.getState().parts['next-run:w:3'].type,'data-widget');
  await act(async()=>f.store.getState().applyWidget({...historyWidget(),version:4}));
  assert.equal(f.store.getState().widgets.w1.current.version,1);assert.equal(f.store.getState().historyPreview,1);
});

test('a run admitted in another tab reports the run lock instead of a stale-head conflict',async t=>{
  const fixture=historyFixture();fixture.history.removeWidget=async()=>{throw new ReportError(409,{code:'RUN_ACTIVE'});};
  const f=await setup(t,fixture);await f.remove();
  assert.match(document.body.textContent!,/Available when the answer finishes/);
  assert.doesNotMatch(document.body.textContent!,/This report changed in another tab/);
  assert.equal(f.store.getState().layout.length,1);
});

test('unavailable report history never falls back to the separate widget undo system',async t=>{
  const f=await setup(t);await act(async()=>f.root.render(<Workspace store={f.store} rendererHost={{supports:()=>false,render:()=>null,
    controls:(_widget,layout)=>layout!({history:<button>Undo answer</button>})}}/>));
  await act(async()=>f.store.setState({history:null}));
  assert.ok(!f.button('Undo answer'),'report tiles must not expose widget-only undo');
  assert.equal(f.button('Undo last report change')!.disabled,true);
});

for(const status of ['refused','failed','cancelled'] as const)test(`selected chart survives an unchanged board refresh after ${status}`,async t=>{
 const f=await setup(t);const before=structuredClone(f.store.getState().widgets.w1.current);
 f.store.getState().select({widgetId:'w1',version:1});
 await act(async()=>{
  f.store.getState().applyPart(part('run',{status,finishReason:'TIMEOUT',widgetIds:[],latencyMs:21000,firstWidgetMs:null,spendMicros:null,budget:'reserved'}),'failed-edit');
  await f.store.getState().loadHistory(true);
 });
 assert.deepEqual(f.store.getState().selection,{widgetId:'w1',version:1});
 assert.deepEqual(f.store.getState().widgets.w1.current,before);
 assert.equal(f.store.getState().activeRuns['failed-edit'],false);
 // Explicit history navigation still discards context for a different board.
 await act(async()=>f.store.getState().previewReport(0));
 assert.equal(f.store.getState().selection,null);
});

test('automatic refresh clears a selected version that was replaced or removed',async t=>{
 const f=await setup(t);
 f.store.getState().select({widgetId:'w1',version:1});
 const changed=f.fixture.snapshot();changed.widgets[0].version=2;changed.widgets[0].spec!.version=2;
 changed.layout[0].widget_version=2;f.fixture.commit(changed,'control','Changed chart','assistant_edit');
 await act(async()=>f.store.getState().loadHistory(true));assert.equal(f.store.getState().selection,null);
 f.store.getState().select({widgetId:'w1',version:2});
 await f.remove();assert.equal(f.store.getState().selection,null);
});
