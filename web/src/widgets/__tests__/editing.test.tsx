import assert from 'node:assert/strict';
import {test} from 'node:test';
import React, {act} from 'react';
import {createRoot} from 'react-dom/client';
import {JSDOM} from 'jsdom';
import {Controls} from '../Controls';
import {createBoardStore} from '../../board/store';
import {createRendererHost} from '../host';
import {createServices} from '../../stream/services';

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

test('failed view Apply preserves the widget and Discard/version changes clear draft and error',async()=>{
 const dom=new JSDOM('<div id="root"></div>',{url:'http://localhost'});
 Object.assign(globalThis,{window:dom.window,document:dom.window.document,HTMLElement:dom.window.HTMLElement,IS_REACT_ACT_ENVIRONMENT:true});
 const root=createRoot(document.getElementById('root')!);const calls:unknown[]=[];
 let version=1;
 const render=()=>root.render(<Controls widgetId="w" version={version} preset="key_number" allowedPresets={['key_number','bar','table']}
  onEdit={async a=>{calls.push(a);throw new Error('Input does not match the frozen contract.');}}/>);
 await act(async()=>render());
 const select=document.querySelector('select')!;
 const button=(text:string)=>Array.from(document.querySelectorAll('button')).find(b=>b.textContent===text);
 assert.deepEqual(Array.from(select.options).map(o=>o.value),['key_number','bar','table']);
 const choose=async(value:string)=>act(async()=>{select.value=value;select.dispatchEvent(new dom.window.Event('change',{bubbles:true}));});
 await choose('bar');await act(async()=>button('Apply')!.click());
 assert.equal(calls.length,1);assert.equal(select.value,'bar');
 assert.equal(document.querySelector('[role="alert"]')?.textContent,'This view is not available for this widget.');
 assert.equal(button('Apply')!.disabled,false);assert.equal(button('Discard')!.disabled,false);
 await act(async()=>button('Discard')!.click());
 assert.equal(select.value,'key_number');assert.equal(button('Apply'),undefined);assert.equal(document.querySelector('[role="alert"]'),null);
 await choose('table');await act(async()=>button('Apply')!.click());
 version=2;await act(async()=>render());
 assert.equal(select.value,'key_number');assert.equal(button('Discard'),undefined);assert.equal(document.querySelector('[role="alert"]'),null);
 await choose('table');await choose('key_number');assert.equal(button('Apply'),undefined);
 await act(async()=>root.unmount());dom.window.close();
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

test('a rejected API edit leaves the actual board widget unchanged',async()=>{
 const dom=new JSDOM('<div id="root"></div>',{url:'http://localhost'});
 Object.assign(globalThis,{window:dom.window,document:dom.window.document,HTMLElement:dom.window.HTMLElement,IS_REACT_ACT_ENVIRONMENT:true});
 const root=createRoot(document.getElementById('root')!);const originalFetch=globalThis.fetch;
 const layout={min_cols:2,min_rows:2,pref_cols:3,pref_rows:2,aspect:null,compact_preset:null,compact_below_cols:null};
 const widget={widget_id:'w',version:1,slot_id:null,state:'ready',spec:{view:{preset:'key_number',slots:{y:'value'}},steps:[],params:[]},render_tables:{main:[]},cells:[],layout_hints:layout,placement:null,diagnostics:[]};
 const interaction={version:1,allowed_presets:['key_number','bar','table'],base_periods:[],render_hash:'hash'};
 let edits=0;
 globalThis.fetch=async(url,options)=>{
  if(String(url)==='/api/reports/report')return Response.json({title:'Synthetic',conversation_id:'conversation',parts:[],user_messages:[],cursors:{},widgets:[widget]});
  if(options?.method==='POST'){edits++;return Response.json({ok:false,error:{message:'This view is not available for this widget.',allowed_values:[]},interaction});}
  return Response.json({ok:true,widget,interaction});
 };
 const store=createBoardStore({reportId:'report'});const services=createServices(()=>{});
 let detach:(()=>void)|undefined;
 try{
  await services.loadReport!('report');detach=services.rendererHost.attach!(store);
  const before=structuredClone(store.getState().widgets.w.current);
  await act(async()=>root.render(<>{services.rendererHost.controls!(store.getState().widgets.w.current)}</>));
  const select=document.querySelector('select')!;
  await act(async()=>{select.value='bar';select.dispatchEvent(new dom.window.Event('change',{bubbles:true}));});
  await act(async()=>Array.from(document.querySelectorAll('button')).find(b=>b.textContent==='Apply')!.click());
  assert.equal(edits,1);assert.deepEqual(store.getState().widgets.w.current,before);
  assert.equal(document.querySelector('[role="alert"]')?.textContent,'This view is not available for this widget.');
 }finally{
  await act(async()=>root.unmount());detach?.();store.dispose();globalThis.fetch=originalFetch;dom.window.close();
 }
});
