import test from 'node:test';
import assert from 'node:assert/strict';
import React,{act} from 'react';
import {createRoot} from 'react-dom/client';
import {JSDOM} from 'jsdom';
import {chatFixture} from '../conversation/__tests__/fixture';
import {createRendererHost} from '../widgets/host';
import {markFor} from '../widgets/selection';
import {createServices} from '../stream/services';
import {createBoardStore} from '../board/store';

test('P6 renderer subscribes to highlights and table rows clear without remounting',async()=>{
 const dom=new JSDOM('<div id="root"></div>');Object.assign(globalThis,{window:dom.window,document:dom.window.document,IS_REACT_ACT_ENVIRONMENT:true});
 const root=createRoot(document.getElementById('root')!);const {widget}=chatFixture();widget.spec!.view.preset='table';
 const host=createRendererHost({onSelect(){},onOpenMark(){}}),row=widget.renderTables.main[0];
 try{await act(async()=>root.render(host.render(widget,{width:400,height:500})));
 const table=document.querySelector('table');
 await act(async()=>(host as any).setHighlight([markFor(row,'main','value')]));
 assert.equal(document.querySelector('[data-evidence-highlight=true]')?.getAttribute('data-row-id'),row.row_id);
 assert.equal(document.querySelector('table'),table);
 await act(async()=>(host as any).setHighlight([]));assert.equal(document.querySelector('[data-evidence-highlight=true]'),null);
 }finally{await act(async()=>root.unmount());dom.window.close();}
});
test('P6 closing evidence cancels metadata and cannot reopen after a late response',async()=>{
 const old=globalThis.fetch;let resolve!:(r:Response)=>void;const pending=new Promise<Response>(r=>resolve=r);const opened:any[]=[];
 globalThis.fetch=async()=>pending;
 try{const services=createServices(data=>opened.push(data));services.onEvidence?.('a','run');
 assert.equal(opened[0]?.loading,true);(services as any).closeEvidence();resolve(Response.json({captures:[{title:'late'}]}));
 await new Promise(r=>setTimeout(r,0));assert.equal(opened.length,1);
 }finally{globalThis.fetch=old;}
});

test('P6 provenance opens cell citations even when row evidence is empty',async()=>{
 const old=globalThis.fetch,f=chatFixture(),opened:any[]=[];
 f.widget.renderTables.main[0].evidence_ids=[];
 const snapshot={report_version:0,layout:[],feedback:[],title:'Fixture',conversation_id:'chat',user_messages:[],parts:f.parts.map((part,i)=>({run_id:'run',seq:i+1,part,display:null})),cursors:{run:99},active_run_ids:[]};
 globalThis.fetch=async url=>Response.json(String(url).startsWith('/api/reports/')?snapshot:{captures:[{title:'Cell source'}]});
 const services=createServices(value=>opened.push(value)),store=createBoardStore({reportId:'chat'});
 try{await services.loadReport('chat');for(const part of f.parts)store.getState().applyPart(part,'run');store.getState().setDisplayed('w1',1);const detach=services.rendererHost.attach!(store);
 const action=services.rendererHost.sourceAction!(f.widget,'ev-AT-2010');assert.ok(action);action();await new Promise(r=>setTimeout(r,0));
 assert.equal(opened.at(-1)?.captures[0]?.title,'Cell source');detach();
 }finally{globalThis.fetch=old;store.dispose();}
});
