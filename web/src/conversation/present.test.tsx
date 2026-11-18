import './__tests__/dom';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import test from 'node:test';
import assert from 'node:assert/strict';
import {Dock} from './Dock';
import {createBoardStore} from '../board/store';
import {reportId,hungaryAnswer} from './__tests__/summary-fixture';
import {gapTitle} from './answer-model';
import {Work} from './Work';
import {chatFixture} from './__tests__/fixture';

test('terminal timeout names time rather than workspace coverage',()=>{
 const store=createBoardStore({reportId});
 store.getState().applyPart({type:'data-run',id:'r',data:{status:'refused',finishReason:'TIMEOUT',widgetIds:[],latencyMs:40000,firstWidgetMs:null,spendMicros:0,budget:'settled'}},'run');
 const html=renderToStaticMarkup(<Dock store={store}/>);
 assert.match(html,/time limit/);assert.doesNotMatch(html,/data is unavailable/);
 store.dispose();
});

test('named check terminal retains its cause-specific message',()=>{
 const store=createBoardStore({reportId});
 store.getState().applyPart({type:'data-run',id:'r',data:{status:'refused',finishReason:'CHECK_FAILED:widget_values:source_mismatch',widgetIds:[],latencyMs:1,firstWidgetMs:null,spendMicros:0,budget:'settled'}},'run');
 const html=renderToStaticMarkup(<Dock store={store}/>);
 assert.match(html,/failed its checks/);assert.doesNotMatch(html,/data is unavailable/);
 store.dispose();
});

test('not applied explanation is visible outside collapsed work details',()=>{
 const store=createBoardStore({reportId});
 store.getState().applyPart({type:'data-understood',id:'u',data:{text:'Rail passengers; Austria',storedAskRef:{askId:'00000000-0000-4000-8000-000000000001',version:1},notApplied:[{text:'per person',why:'unsupported_operation'}],focusClaimIds:[]}},'run');
 store.getState().applyPart({type:'data-run',id:'r',data:{status:'needs_input',finishReason:'awaiting_choice',widgetIds:[],latencyMs:1,firstWidgetMs:null,spendMicros:0,budget:'settled'}},'run');
 const html=renderToStaticMarkup(<Dock store={store}/>);
 assert.match(html,/This calculation is not supported/);
 assert.match(html,/class="not-applied-note"/);
 store.dispose();
});

test('rolling coverage retains the checked explanation in the visible callout',()=>{
 const item=hungaryAnswer().coverage[0];
 item.gap!.missingReason='incomplete_period';
 item.gap!.metricLabel='trailing 3-year mean of Rail passengers';
 item.detail="Hungary's trailing 3-year mean has incomplete rolling windows; all periods in each window are required.";
 assert.ok(gapTitle(item).includes(item.detail));assert.match(gapTitle(item),/Hungary, 2015–2020/);
});

test('derived suppression callout explains the inputs rather than a withheld calculation',()=>{
 const item=hungaryAnswer().coverage[0];
 item.detail='The growth rate could not be calculated because Eurostat suppressed input values.';
 assert.ok(gapTitle(item).includes(item.detail));assert.match(gapTitle(item),/Hungary, 2015–2020/);
});

test('calculation work details name CAGR instead of endpoint subtraction',()=>{
 const f=chatFixture();
 const annotation=f.widget.renderTables.annotations.find(a=>a.values._vw_first_period)!;
 annotation.values._vw_measure_label='compound annual growth rate of Rail passengers';
 annotation.values._vw_period_text='from 2010 to 2014';
 f.widget.renderTables.annotations=[annotation];
 const html=renderToStaticMarkup(<Work parts={[]} running={false} widgets={[f.widget]} sources={[]} bindings={{value:()=>undefined,quote:()=>undefined}}/>);
 assert.match(html,/Checked compound annual growth rate of Rail passengers from 2010 to 2014/);
 assert.doesNotMatch(html,/Last value minus first value/);
});
