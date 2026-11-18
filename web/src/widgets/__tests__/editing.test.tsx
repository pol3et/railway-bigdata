import assert from 'node:assert/strict';
import {test} from 'node:test';
import React, {act} from 'react';
import {createRoot} from 'react-dom/client';
import {JSDOM} from 'jsdom';
import {Controls} from '../Controls';
import {createBoardStore} from '../../board/store';
import {createRendererHost} from '../host';
import {createServices} from '../../stream/services';

test('views apply immediately and keep focus on their segmented button',async()=>{
 const dom=new JSDOM('<div id="root"></div>',{url:'http://localhost'});
 Object.assign(globalThis,{window:dom.window,document:dom.window.document,HTMLElement:dom.window.HTMLElement,IS_REACT_ACT_ENVIRONMENT:true});
 const root=createRoot(document.getElementById('root')!);const calls:unknown[]=[];
 await act(async()=>root.render(<Controls widgetId="x" version={1} preset="line" allowedPresets={['line','table']} onEdit={async a=>{calls.push(a);}}/>));
 const button=document.querySelector<HTMLButtonElement>('[aria-label="Table"]')!;
 await act(async()=>{button.focus();button.click();});
 assert.equal(calls.length,1);assert.equal(document.activeElement===button,true);
 assert.deepEqual(calls[0],{widget_id:'x',base_version:1,kind:'view',preset:'table',base_period:null});
 assert.ok(!document.body.textContent?.includes('Apply'));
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

test('failed immediate view edit preserves the selected view and version changes clear error',async()=>{
 const dom=new JSDOM('<div id="root"></div>',{url:'http://localhost'});
 Object.assign(globalThis,{window:dom.window,document:dom.window.document,HTMLElement:dom.window.HTMLElement,IS_REACT_ACT_ENVIRONMENT:true});
 const root=createRoot(document.getElementById('root')!);const calls:unknown[]=[];
 let version=1;
 const render=()=>root.render(<Controls widgetId="w" version={version} preset="key_number" allowedPresets={['key_number','bar','table']}
  onEdit={async a=>{calls.push(a);throw new Error('Input does not match the frozen contract.');}}/>);
 await act(async()=>render());
 const button=(label:string)=>document.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`)!;
 assert.deepEqual(Array.from(document.querySelectorAll('.vw-view-switch button')).map(b=>b.getAttribute('aria-label')),['Key number','Bar','Table']);
 const choose=async(label:string)=>act(async()=>button(label).click());
 await choose('Bar');
 assert.equal(calls.length,1);assert.equal(button('Key number').getAttribute('aria-pressed'),'true');
 assert.equal(document.querySelector('[role="alert"]')?.textContent,'This view is not available for this widget.');
 assert.equal(button('Bar').disabled,false);
 await choose('Table');assert.equal(calls.length,2);
 version=2;await act(async()=>render());
 assert.equal(button('Key number').getAttribute('aria-pressed'),'true');assert.equal(document.querySelector('[role="alert"]'),null);
 await choose('Key number');assert.equal(calls.length,2,'current view does not write a new version');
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
  if(options?.method==='POST'){edits++;return Response.json({ok:false,error:{message:'This view is not available for this widget.',allowed_values:['key_number','source_comparison']},interaction});}
  return Response.json({ok:true,widget,interaction});
 };
 const store=createBoardStore({reportId:'report'});const services=createServices(()=>{});
 let detach:(()=>void)|undefined;
 try{
  await services.loadReport!('report');detach=services.rendererHost.attach!(store);
  const before=structuredClone(store.getState().widgets.w.current);
  await act(async()=>root.render(<>{services.rendererHost.controls!(store.getState().widgets.w.current)}</>));
  await act(async()=>document.querySelector<HTMLButtonElement>('[aria-label="Bar"]')!.click());
  assert.equal(edits,1);assert.deepEqual(store.getState().widgets.w.current,before);
  assert.equal(document.querySelector('[role="alert"]')?.textContent,'This view is not available for this widget. Available: Key number, Source comparison');
 }finally{
  await act(async()=>root.unmount());detach?.();store.dispose();globalThis.fetch=originalFetch;dom.window.close();
 }
});
