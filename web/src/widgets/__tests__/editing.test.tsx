import assert from 'node:assert/strict';
import {test} from 'node:test';
import React, {act} from 'react';
import {createRoot} from 'react-dom/client';
import {JSDOM} from 'jsdom';
import {Controls} from '../Controls';
import {createBoardStore} from '../../board/store';
import {createRendererHost} from '../host';

test('view drafts require Apply and Discard does not mutate',async()=>{
 const dom=new JSDOM('<div id="root"></div>',{url:'http://localhost'});
 Object.assign(globalThis,{window:dom.window,document:dom.window.document,HTMLElement:dom.window.HTMLElement,IS_REACT_ACT_ENVIRONMENT:true});
 const root=createRoot(document.getElementById('root')!);const calls:unknown[]=[];
 await act(async()=>root.render(<Controls widgetId="x" version={1} preset="line" allowedPresets={['line','table']} onEdit={async a=>{calls.push(a);}}/>));
 const select=document.querySelector('select')!;
 await act(async()=>{select.value='table';select.dispatchEvent(new dom.window.Event('change',{bubbles:true}));});
 assert.equal(calls.length,0);
 assert.ok(document.body.textContent?.includes('Apply'));
 const button=(text:string)=>Array.from(document.querySelectorAll('button')).find(b=>b.textContent===text)!;
 await act(async()=>{button('Discard').focus();button('Discard').click();});assert.equal(document.activeElement===select,true);assert.equal(select.value,'line');assert.equal(calls.length,0);
 await act(async()=>{select.value='table';select.dispatchEvent(new dom.window.Event('change',{bubbles:true}));});
 await act(async()=>{button('Apply').focus();button('Apply').click();});assert.equal(calls.length,1);assert.equal(document.activeElement===select,true);
 await act(async()=>root.unmount());dom.window.close();
});

test('direct board updates never invent a run and ignore older versions',()=>{
 const store=createBoardStore({reportId:'test'});
 assert.equal(typeof store.getState().applyWidget,'function');
 const data={widgetId:'w',version:2,slotId:null,state:'empty',spec:null,renderTables:{main:[]},cells:[],layoutHints:{minCols:2,minRows:2,prefCols:6,prefRows:4,aspect:null,compactPreset:null,compactBelowCols:null},placement:{mode:'replace',anchorWidgetId:null},diagnostics:[]} as any;
 store.getState().applyWidget(data);store.getState().applyWidget({...data,version:1});
 assert.equal(store.getState().widgets.w.current.version,2);
 assert.deepEqual(store.getState().activeRuns,{});assert.deepEqual(store.getState().parts,{});
 store.dispose();
});

test('base control follows the displayed index when earlier indices remain',async()=>{
 const dom=new JSDOM('<div id="root"></div>',{url:'http://localhost'});
 Object.assign(globalThis,{window:dom.window,document:dom.window.document,HTMLElement:dom.window.HTMLElement,IS_REACT_ACT_ENVIRONMENT:true});
 const root=createRoot(document.getElementById('root')!);
 const widget={widgetId:'w',version:4,spec:{view:{preset:'table',slots:{y:'index_second'}},
  steps:[{id:'first',op:'rescale',as:'index_first'},{id:'second',op:'rescale',as:'index_second'}],
  params:[{value:'2010',binds:[{item_id:'first',field:'base_period'}]},{value:'2011',binds:[{item_id:'second',field:'base_period'}]}]}} as any;
 const host=createRendererHost({onSelect:()=>{},onOpenMark:()=>{},onEdit:async()=>{}});
 await act(async()=>root.render(<>{host.controls!(widget)}</>));
 assert.equal(document.querySelector<HTMLSelectElement>('select[aria-label="Base period"]')!.value,'2011');
 await act(async()=>root.unmount());dom.window.close();
});
