import test from 'node:test';
import assert from 'node:assert/strict';
import {chatFixture} from '../conversation/__tests__/fixture';
import {createServices} from './services';
import {createBoardStore} from '../board/store';
import type {StreamWidget} from '../generated/contracts';
import type {WidgetPart} from '../board/types';
import {historyFixture} from '../board/__tests__/history-fixture';

function wire(widget:WidgetPart):StreamWidget {
 const h=widget.layoutHints;
 return {widget_id:widget.widgetId,version:widget.version,slot_id:widget.slotId,state:widget.state,spec:widget.spec,
  render_tables:widget.renderTables,cells:widget.cells,placement:null,diagnostics:[],
  layout_hints:{min_cols:h.minCols,min_rows:h.minRows,pref_cols:h.prefCols,pref_rows:h.prefRows,
   aspect:h.aspect,compact_preset:h.compactPreset,compact_below_cols:h.compactBelowCols}};
}

test('a timed-out edit keeps the checked chart selection in the next chat request',async()=>{
 const f=chatFixture(),oldFetch=globalThis.fetch,posts:any[]=[],history=historyFixture(0);
 const saved=history.snapshot();saved.widgets=[wire(f.widget)];
 saved.layout=[{item_id:'w1',widget_version:1,col:0,row:0,width:6,height:4,breakpoint:'desktop'}];
 history.commit(saved,'chat','Added chart','assistant_edit');
 const snapshot={...history.snapshot(),parts:f.parts.map((part,i)=>({run_id:'original',seq:i+1,part,display:null})),
  conversation_id:'chat',cursors:{original:99},active_run_ids:[]};
 globalThis.fetch=async(url,init)=>{
  if(String(url)==='/api/reports/chat')return Response.json(snapshot);
  if(String(url).startsWith('/api/evidence/'))return Response.json({captures:[]});
  assert.equal(url,'/api/chat');posts.push(JSON.parse(String(init?.body)));
  return new Response('',{headers:{'x-run-id':'next-edit'}});
 };
 const services=createServices(()=>{}),store=createBoardStore({reportId:'chat',historyRepository:history.history});
 try{
  await services.loadReport('chat');const detach=services.rendererHost.attach!(store);
  try{
   services.rendererHost.sourceAction!(f.widget,'ev-AT-2010')!();
   store.getState().applyPart({type:'data-run',id:'timeout',data:{status:'refused',finishReason:'TIMEOUT',
    widgetIds:[],latencyMs:21000,firstWidgetMs:null,spendMicros:null,budget:'reserved'}},'failed-edit');
   await store.getState().loadHistory(true);
   const selection=store.getState().selection;assert.ok(selection);
   await services.onSend!({reportId:'chat',text:'Return to a line chart.',selection:[selection]});
   assert.equal(posts[0].selection[0].widget_id,'w1');
   assert.equal(posts[0].selection[0].version,1);
   assert.deepEqual(posts[0].selection[0].row_ids,['AT:2010']);
   assert.equal(posts[0].selection[0].render_hash,'a'.repeat(64));
  }finally{detach();}
 }finally{globalThis.fetch=oldFetch;store.dispose();}
});

test('accepted snapshot addition opens each citation using its journal source run without a widget event',async()=>{
 const f=chatFixture(),oldFetch=globalThis.fetch,requests:string[]=[],opened:any[]=[];
 const snapshot={report_version:2,layout:[],feedback:[],title:'Accepted addition',conversation_id:'chat',user_messages:[],
  parts:f.sources.slice(0,2).map((source,i)=>({run_id:`source-run-${i}`,seq:1,part:{type:'data-source',id:source.evidenceId,data:source},display:null})),
  widgets:[wire(f.widget)],cursors:{'source-run-0':1,'source-run-1':1},active_run_ids:[]};
 // A derived cell can cite sources emitted by different runs in the report.
 f.widget.cells[0].citations.push(f.widget.cells[1].citations[0]);
 globalThis.fetch=async url=>{
  const path=String(url);requests.push(path);
  if(path==='/api/reports/chat')return Response.json(snapshot);
  if(path==='/api/evidence/ev-AT-2010?run_id=source-run-0')return Response.json({captures:[{observation:{geo:'AT',period:'2010',value:'239974'}}]});
  if(path==='/api/evidence/ev-AT-2011?run_id=source-run-1')return Response.json({captures:[{observation:{geo:'AT',period:'2011',value:'244471'}}]});
  throw new Error('Unexpected request: '+path);
 };
 const services=createServices(data=>opened.push(data)),store=createBoardStore({reportId:'chat'});
 try {
  await services.loadReport('chat');const detach=services.rendererHost.attach!(store);
  try {
   services.rendererHost.sourceAction!(f.widget,'ev-AT-2010')!();
   await new Promise(resolve=>setTimeout(resolve,0));
   assert.deepEqual(requests.slice(1).sort(),['/api/evidence/ev-AT-2010?run_id=source-run-0','/api/evidence/ev-AT-2011?run_id=source-run-1']);
   assert.equal(opened.at(-1)?.loading,undefined);
   assert.equal(opened.at(-1)?.unavailableSources,0);
   assert.deepEqual(opened.at(-1)?.captures.map((c:any)=>c.observation.period),['2010','2011']);
   // Missing provenance must show unavailable, never borrow an unrelated run.
   services.rendererHost.sourceAction!(f.widget,'ev-AT-2012')!();
   await new Promise(resolve=>setTimeout(resolve,0));
   assert.equal(requests.length,3);
   assert.equal(opened.at(-1)?.unavailableSources,1);
   assert.deepEqual(opened.at(-1)?.captures,[]);
  } finally {detach();}
 } finally {globalThis.fetch=oldFetch;store.dispose();}
});

test('whole-widget selection replaces a cached cell; selecting a source again still sends the cell',async()=>{
 const f=chatFixture(),oldFetch=globalThis.fetch,posts:any[]=[];
 const snapshot={report_version:1,layout:[],feedback:[],title:'Fixture',conversation_id:'chat',user_messages:[],
  parts:f.parts.map((part,i)=>({run_id:'run',seq:i+1,part,display:null})),cursors:{run:99},active_run_ids:[]};
 globalThis.fetch=async(url,init)=>{
  if(String(url)==='/api/reports/chat')return Response.json(snapshot);
  if(String(url).startsWith('/api/evidence/'))return Response.json({captures:[]});
  assert.equal(url,'/api/chat');posts.push(JSON.parse(String(init?.body)));
  return new Response('',{headers:{'x-run-id':`edit-${posts.length}`}});
 };
 const services=createServices(()=>{}),store=createBoardStore({reportId:'chat'});
 try {
  await services.loadReport('chat');const detach=services.rendererHost.attach!(store);
  try {
   const selectSource=services.rendererHost.sourceAction!(f.widget,'ev-AT-2010')!;
   selectSource();services.closeEvidence();
   services.rendererHost.selectWidget?.(f.widget);
   store.getState().select({widgetId:'w1',version:1});
   await services.onSend!({reportId:'chat',text:'Index to 2010',selection:[store.getState().selection!]});
   assert.deepEqual(posts[0].selection,[{kind:'widget',widget_id:'w1',version:1,render_hash:'a'.repeat(64),row_ids:[],keys:{},column:null,range:null,passage_id:null,char_span:null}]);
   selectSource();
   await services.onSend!({reportId:'chat',text:'Explain this value',selection:[store.getState().selection!]});
   assert.equal(posts[1].selection[0].kind,'cell');
   assert.deepEqual(posts[1].selection[0].row_ids,['AT:2010']);
   assert.equal(posts[1].selection[0].column,'value');
  } finally {detach();}
 } finally {globalThis.fetch=oldFetch;store.dispose();}
});

test('accepted country replacement uses its checked query receipts instead of the original widget run',async()=>{
 const f=chatFixture(),oldFetch=globalThis.fetch,requests:string[]=[],opened:any[]=[];
 const original=structuredClone(f.widget),replacement=structuredClone(f.widget);
 replacement.version=2;replacement.spec!.version=2;
 replacement.renderTables.main.forEach(row=>{row.values._vw_version=2;});
 const snapshot={report_version:2,layout:[],feedback:[],title:'Accepted country edit',conversation_id:'chat',user_messages:[],
  parts:[{run_id:'original-run',seq:1,part:{type:'data-widget',id:'w1',data:original},display:null},
   ...f.sources.map(source=>({run_id:'checked-country-run',seq:1,part:{type:'data-source',id:source.evidenceId,data:source},display:null}))],
  widgets:[wire(replacement)],cursors:{'original-run':1,'checked-country-run':3},active_run_ids:[]};
 globalThis.fetch=async url=>{
  const path=String(url);requests.push(path);
  if(path==='/api/reports/chat')return Response.json(snapshot);
  if(path==='/api/evidence/ev-AT-2010?run_id=checked-country-run')return Response.json({captures:[{observation:{value:'239974'}}]});
  throw new Error('Wrong frozen run: '+path);
 };
 const services=createServices(data=>opened.push(data)),store=createBoardStore({reportId:'chat'});
 try{
  await services.loadReport('chat');const detach=services.rendererHost.attach!(store);
  try{
   services.rendererHost.sourceAction!(replacement,'ev-AT-2010')!();
   await new Promise(resolve=>setTimeout(resolve,0));
   assert.deepEqual(requests.slice(1),['/api/evidence/ev-AT-2010?run_id=checked-country-run']);
   assert.equal(opened.at(-1)?.unavailableSources,0);
  }finally{detach();}
 }finally{globalThis.fetch=oldFetch;store.dispose();}
});
