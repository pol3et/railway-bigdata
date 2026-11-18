import './__tests__/dom';
import React,{act} from 'react';
import test from 'node:test';
import assert from 'node:assert/strict';
import {renderToStaticMarkup} from 'react-dom/server';
import {createRoot} from 'react-dom/client';
import {JSDOM} from 'jsdom';
import {Dock} from './Dock';
import {createBoardStore} from '../board/store';
import type {ShellPart} from '../board/types';
import recorded from './__tests__/notheld-turn.json';

const fixture=()=>structuredClone(recorded) as ShellPart[];
function render(parts=fixture(), mode:'live'|'replay'='replay') {
 const store=createBoardStore({reportId:'notheld-report'});
 for(const part of parts)store.getState().applyPart(part,'notheld-run',mode);
 try{return new JSDOM(renderToStaticMarkup(<Dock store={store} onRetry={async()=>{}} onApplyAskPatch={async()=>{}} onReadWebSearch={async()=>({} as never)} onWebSearch={async()=>({} as never)}/>)).window.document;}
 finally{store.dispose();}
}

for(const mode of ['live','replay'] as const)test(`notheld: ${mode} retains statement, choices, search and limitations in order`,()=>{
 const parts=fixture(),answer=parts.find(p=>p.type==='data-answer')!.data,question=parts.find(p=>p.type==='data-question')!.data;
 const doc=render(parts,mode),body=doc.querySelector('.answer-card');assert.ok(body,'question must not replace the rest of the answer');
 const text=body.textContent!;
 const ordered=[answer.coverage[0].detail,question.text,...question.options.map(o=>o.label),answer.nextActions[0].label,answer.limitations[1]];
 let previous=-1;
 for(const line of ordered){const index=text.indexOf(line);assert.ok(index>previous,`missing or out of order: ${line}`);previous=index;assert.equal(text.split(line).length-1,1);}
 assert.equal(body.querySelectorAll('.question-card').length,1);
 assert.equal(body.querySelectorAll('.gap-callout').length,0,'held alternatives are choices, not duplicate coverage cards');
 assert.equal(body.querySelectorAll('.question-options button').length,4);
 assert.equal(body.querySelector('.limitations')?.textContent,answer.limitations[1]);
 assert.doesNotMatch(doc.querySelector('.conversation-history')!.textContent!,/Partial:|Retry/);
 assert.doesNotMatch(doc.querySelector('.work-trigger')?.textContent??'',/Waiting|Stopped/);
 assert.equal(doc.querySelector('.work-step-icon[aria-label="Stopped"]'),null,'coverage is a completed check, not a stopped operation');
 const details=doc.querySelector('[aria-label="Held coverage"]');assert.ok(details,'retain all six held series and their periods in work details');
 assert.equal(details.querySelectorAll('li').length,6);
 for(const item of answer.coverage.filter(c=>c.state==='covered'))assert.ok(details.textContent!.includes(item.scope)&&details.textContent!.includes(item.detail));
});

test('notheld: wording comes from event data, including a different measure and country',()=>{
 const parts=fixture(),answer=parts.find(p=>p.type==='data-answer')!.data,question=parts.find(p=>p.type==='data-question')!.data;
 const statement='Station accessibility for Finland is not held.';
 answer.coverage=[{scope:'Station accessibility',state:'not_covered',detail:statement,fetchCandidates:[]}];
 answer.limitations=[statement,'The held data cannot explain this change.'];
 answer.nextActions[0].label='Find station accessibility sources for Finland';
 question.text='Choose another recorded measure or find sources.';question.options=question.options.slice(0,1);question.options[0].label='Show the held Finnish passenger series';
 const body=render(parts).querySelector('.answer-card')!;assert.ok(body);
 for(const line of [statement,question.text,question.options[0].label,answer.nextActions[0].label,answer.limitations[1]])assert.ok(body.textContent!.includes(line));
 assert.doesNotMatch(body.textContent!,/Austria|kilometres of railway track/);
});

test('notheld: an embedded coverage question also composes with the answer',()=>{
 const parts=fixture(),question=parts.find(p=>p.type==='data-question')!.data,answer=parts.find(p=>p.type==='data-answer')!.data;
 answer.question={text:question.text,options:question.options.map(({id,label,consequence})=>({id,label,consequence}))};
 const doc=render(parts.filter(p=>p.type!=='data-question')),body=doc.querySelector('.answer-card')!;
 assert.equal(body.querySelectorAll('.question-card').length,1);
 assert.equal(body.querySelectorAll('.gap-callout').length,0);
 for(const line of [answer.coverage[0].detail,question.text,...question.options.map(o=>o.label),answer.nextActions[0].label,answer.limitations[1]])assert.equal(body.textContent!.split(line).length-1,1);
 assert.equal(doc.querySelector('[aria-label="Held coverage"]')?.querySelectorAll('li').length,6);
});

test('notheld: a terminal-only unsupported answer still explains its cause without a failure prefix',()=>{
 const terminal=fixture().find(p=>p.type==='data-run')!;terminal.data.finishReason='UNSUPPORTED_REQUEST';
 const text=render([terminal]).querySelector('.conversation-history')!.textContent!;
 assert.match(text,/This request is not supported/);assert.doesNotMatch(text,/Partial:|Failed:|Retry/);
});

for(const reason of ['MEASURE_NOT_HELD','UNSUPPORTED_FEATURE','UNSUPPORTED_REQUEST'])test(`notheld: ${reason} is coverage, with no retry or failure prefix`,()=>{
 const parts=fixture();parts.find(p=>p.type==='data-run')!.data.finishReason=reason;
 const text=render(parts).querySelector('.conversation-history')!.textContent!;
 assert.doesNotMatch(text,/Partial:|Failed:|Unable to answer:|Retry/);
});

test('notheld: typed unsupported limitation remains visible even without coverage or question',()=>{
 const parts=fixture().filter(p=>p.type!=='data-question'),answer=parts.find(p=>p.type==='data-answer')!.data;
 answer.coverage=[];answer.limitations=[];answer.nextActions=[];answer.answerType='refusal';
 answer.limitation={version:'statistics-limitation/2',reason:'unsupported_request',code:'UNSUPPORTED_REQUEST',message:'This operation is outside the available scope. Choose a held alternative.'};
 parts.find(p=>p.type==='data-run')!.data.finishReason='UNSUPPORTED_REQUEST';
 const text=render(parts).querySelector('.conversation-history')!.textContent!;
 assert.equal(text.split(answer.limitation.message).length-1,1);assert.doesNotMatch(text,/Partial:|Failed:|Retry/);
});

for(const reason of ['TIMEOUT','MODEL_UNAVAILABLE'])test(`notheld: ${reason} remains retryable even if event text says not held`,()=>{
 const parts=fixture();parts.find(p=>p.type==='data-run')!.data.finishReason=reason;
 const doc=render(parts),status=doc.querySelector('.run-status');assert.ok(status);
 assert.match(status.textContent!,/Partial:/);assert.ok([...status.querySelectorAll('button')].some(b=>b.textContent==='Retry'));
});

test('notheld: a partial data gap without a retryable cause does not invite retry',()=>{
 const parts=fixture();parts.find(p=>p.type==='data-run')!.data.finishReason='answered';
 const doc=render(parts);assert.ok(doc.querySelector('.run-status'));
 assert.ok(![...doc.querySelectorAll('.run-status button')].some(b=>b.textContent==='Retry'));
});

test('notheld: separately delivered question and terminal events announce the final coverage answer',async()=>{
 const store=createBoardStore({reportId:'notheld-report'}),parts=fixture();
 store.getState().applyPart(parts[0],'notheld-run');
 const host=document.createElement('div');document.body.append(host);const root=createRoot(host);
 const before=Object.getOwnPropertyDescriptor(globalThis,'IS_REACT_ACT_ENVIRONMENT');
 Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true});
 try{
  await act(async()=>root.render(<Dock store={store}/>));
  for(const part of parts.slice(1))await act(async()=>store.getState().applyPart(part,'notheld-run'));
  assert.match(host.querySelector('[role="status"]')!.textContent!,/^Answer ready/);
  assert.doesNotMatch(host.querySelector('[role="status"]')!.textContent!,/Waiting|Partial/);
 }finally{await act(async()=>root.unmount());host.remove();store.dispose();if(before)Object.defineProperty(globalThis,'IS_REACT_ACT_ENVIRONMENT',before);else Reflect.deleteProperty(globalThis,'IS_REACT_ACT_ENVIRONMENT');}
});
