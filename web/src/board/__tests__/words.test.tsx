import React from 'react';
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {renderToStaticMarkup} from 'react-dom/server';
import {JSDOM} from 'jsdom';
import {ReportHeader} from '../../shell/ReportHeader';
import {createBoardStore} from '../store';
import {Tile} from '../Tile';
import {Board} from '../Board';
import {widget} from './fixtures';
import {historyFixture} from './history-fixture';
import {Work} from '../../conversation/Work';
import {answer} from './fixtures';
import {answerBindings,cellText} from '../../conversation/answer-model';
import {cell} from './fixtures';

function header(options:{readOnly?:boolean; running?:boolean; history?:boolean; preview?:number}={}) {
  const store=createBoardStore({reportId:'words'});
  store.setState({saveState:'saved'});
  if(options.history)store.setState({history:historyFixture().versions(),historySelected:1});
  if(options.running)store.setState({activeRuns:{run:true}});
  if(options.preview)store.setState({historyPreview:options.preview});
  const doc=new JSDOM(renderToStaticMarkup(<ReportHeader store={store} title="Rail report" readOnly={options.readOnly}
    chatExpanded toggleChat={()=>{}}/>)).window.document;
  store.dispose();return doc;
}
test('fresh and active reports have honest state words without empty version counters',()=>{
  const fresh=header();
  assert.equal(fresh.querySelector('.history-version')!.textContent!.trim(),'No changes yet ▾');
  const live=header({running:true});
  assert.equal(live.querySelector('.save-state')!.textContent,'Updating report…');
  assert.doesNotMatch(live.body.textContent!,/v0|layout editing not in this version/);
});
test('history, preview and read-only states use words',()=>{
  const saved=header({history:true});
  assert.equal(saved.querySelector('.history-version')!.textContent!.trim(),'Version 1 ▾');
  assert.match(header({history:true,preview:1}).querySelector('.history-banner')!.textContent!,/^Viewing version 1/);
  assert.equal(header({readOnly:true}).querySelector('.save-state')!.textContent,'Read-only report');
});
test('tile version action and last available result have ordinary words',()=>{
  const current=widget('words',2,'error'),previous=widget('words',1);
  const doc=new JSDOM(renderToStaticMarkup(<Tile entry={{current,lastGood:previous}}/>)).window.document;
  assert.doesNotMatch(doc.body.textContent!,/\bv\d+\b/);
  assert.match(doc.body.textContent!,/Last available result/);
  assert.match(doc.body.textContent!,/History/);
});
test('a legacy gap without a display reason keeps its code out of work text',()=>{
  const value=answer();value.claims=[];
  value.coverage=[{scope:'Rail passengers',state:'partial',detail:'Missing observations',fetchCandidates:[],
    gap:{version:'statistics-gap/1',metricId:'rail.passengers',metricLabel:'Rail passengers',geo:'HU',
      bindingId:'eurostat.rail_pa_total.ths_pas',bindingVersionId:'binding',publisher:'Eurostat',frequency:'A',
      missingReason:'not_observed',ranges:[{from:'2025',to:'2025'}],cells:[{period:'2025',field:'value',handle:null,
        rowId:null,missingReason:'not_observed',missingDetail:null,cellFlags:[]}]}}];
  const doc=new JSDOM(renderToStaticMarkup(<Work parts={[]} answer={value} running={false} widgets={[]}
    bindings={{value:()=>undefined,quote:()=>undefined}} sources={[]}/>)).window.document;
  assert.doesNotMatch(doc.body.textContent!,/not_observed|rail_pa_total|rail\.passengers/);
  assert.equal(doc.querySelector('td[title="not_observed"]')?.textContent,'Reason unavailable');
});
test('work values use the formatted widget cell when display carries only a raw API value',()=>{
  const w=widget(),ref={ref:'v1',handle:'result',rowId:'row',column:'value'};
  w.spec!.sources[0].handle='result';
  w.cells=[{...cell('1234.50'),unit_label:'MIO_PKM'}];
  w.renderTables.main=[{row_id:'row',values:{_vw_cell_value:0},cells:{},evidence_ids:[]}];
  const bindings=answerBindings([w],{claims:[{claim_id:'claim',segments:[{kind:'value',text:'1,234.50',ref,
    cell:{value:'1234.50',value_status:'observed',cell_flags:[],missing_reason:null,missing_detail:null,flags:[]} as never}]}]});
  assert.equal(cellText(bindings.value(ref)!),'1,234.50 million passenger-km');
});
test('two views of one frozen value resolve consistently; conflicting presentations stay unavailable',()=>{
  const w=widget(),ref={ref:'v1',handle:'result',rowId:'row',column:'value'};
  w.spec!.sources[0].handle='result';w.cells=[cell('1234.50')];
  w.renderTables.main=[{row_id:'row',values:{_vw_cell_value:0},cells:{},evidence_ids:[]}];
  const alternate=structuredClone(w);alternate.widgetId='second-view';
  assert.equal(answerBindings([w,alternate]).value(ref)?.display,'1234.50');
  alternate.cells[0].value='999';
  assert.equal(answerBindings([w,alternate]).value(ref),undefined);
});
test('an unavailable saved tile keeps its identifier and version in a tooltip',()=>{
  const store=createBoardStore({reportId:'words'}),id='00000000-0000-4000-8000-000000000001';
  store.setState({layout:[{item_id:id,widget_version:4,col:0,row:0,width:6,height:4,breakpoint:'desktop'}]});
  const doc=new JSDOM(renderToStaticMarkup(<Board store={store}/>)).window.document;
  assert.equal(doc.querySelector('article[role="status"]')?.textContent,'Saved result unavailable');
  assert.match(doc.querySelector('article[role="status"]')?.getAttribute('title')??'',new RegExp(id));
  assert.doesNotMatch(doc.body.textContent!,/00000000|v4/);
  store.dispose();
});
