import test from 'node:test';
import assert from 'node:assert/strict';
import {boundMark} from './bound-values';
import {chatFixture} from '../conversation/__tests__/fixture';
import {createServices} from './services';
import {createBoardStore} from '../board/store';
import React from 'react';

test('bound value finds its exact source row and chart mark, retaining the frozen version',()=>{
 const {widget}=chatFixture();widget.renderTables.main.forEach(row=>Object.assign(row.values,{_vw_widget_id:widget.widgetId,_vw_version:widget.version,_vw_row_id:row.row_id,_vw_render_hash:'a'.repeat(64)}));
 widget.spec!.sources[0].handle='result';
 const ref={handle:'result',row_id:'AT:2010',column:'value'},segment={kind:'value' as const,text:'239,974',ref,cell:widget.cells[0],evidence_ids:['ev-AT-2010']};
 const found=boundMark(segment,[widget]);assert.ok(found);assert.equal(found.selection.row_ids[0],'AT:2010');assert.equal(found.selection.version,1);assert.equal(found.selection.column,'value');assert.ok(found.marks.length>0);
 assert.equal(boundMark({...segment,ref:{...ref,handle:'foreign'}},[widget]),undefined);
 assert.equal(boundMark({...segment,cell:{...widget.cells[0],value:'999'}},[widget]),undefined);
 assert.equal(boundMark(segment,[widget,widget]),undefined);
});
test('service opens evidence and highlights only the displayed version pinned by the answer',async()=>{
 const f=chatFixture(),oldFetch=globalThis.fetch,opened:unknown[]=[],requests:string[]=[];
 const snapshot={report_version:0,layout:[],feedback:[],title:'Fixture',conversation_id:'chat',user_messages:[],parts:f.parts.map((part,i)=>({run_id:'run',seq:i+1,part,display:null})),cursors:{run:99},active_run_ids:[]};
 globalThis.fetch=async url=>{requests.push(String(url));return Response.json(String(url).startsWith('/api/reports/')?snapshot:{captures:[]});};
 const services=createServices(data=>opened.push(data)),store=createBoardStore({reportId:'chat'});
 try{await services.loadReport('chat');for(const p of f.parts)store.getState().applyPart(p,'run');store.getState().setDisplayed('w1',1);const detach=services.rendererHost!.attach!(store);
 const segment={kind:'value' as const,text:'239,974',ref:{handle:'result',row_id:'AT:2010',column:'value'},cell:f.widget.cells[0],evidence_ids:['ev-AT-2010']};
 services.onBoundValue!(segment,'run');assert.deepEqual(store.getState().selection,{widgetId:'w1',version:1});
 const rendered=services.rendererHost!.render(f.widget,{width:400,height:300}) as React.ReactElement<{children:React.ReactElement<{highlight:{row_id:string}[]}>}>;
 assert.equal(rendered.props.children.props.highlight[0].row_id,'AT:2010');
 await new Promise(r=>setTimeout(r,0));assert.ok(requests.some(r=>r.includes('/api/evidence/ev-AT-2010?run_id=run')));assert.equal(opened.filter((data:any)=>!data.loading).length,1);
 store.getState().select(null);store.getState().setDisplayed('w1',2);services.onBoundValue!(segment,'run');assert.equal(store.getState().selection,null);detach();
 }finally{globalThis.fetch=oldFetch;store.dispose();}
});
