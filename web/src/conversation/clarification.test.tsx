import './__tests__/dom';
import React from 'react';
import test from 'node:test';
import assert from 'node:assert/strict';
import {renderToStaticMarkup} from 'react-dom/server';
import {JSDOM} from 'jsdom';
import {Dock} from './Dock';
import {Answer} from './cards/Answer';
import {claimsText} from './answer-model';
import {createBoardStore} from '../board/store';
import type {AnswerPart, ShellPart} from '../board/types';
import {alternative, question} from '../stream/agentic-fixtures';
import recorded from './__tests__/clarification-turn.json';

const run='89c3500d-653a-468b-9892-f99d5b544c78';
const prompt=recorded[0].data.limitations![0];
const answer=()=>structuredClone(recorded[0].data) as AnswerPart;
function render(parts:ShellPart[]){
 const store=createBoardStore({reportId:'report'});
 for(const part of parts)store.getState().applyPart(part,run,'replay');
 try{return new JSDOM(renderToStaticMarkup(<Dock store={store} onRetry={async()=>{}} onApplyAskPatch={async()=>{}}/>)).window.document;}
 finally{store.dispose();}
}

test('recorded clarification is the main question once, without a refusal or false failure',()=>{
 const doc=render(structuredClone(recorded) as ShellPart[]);
 assert.equal(doc.querySelector('.question-card strong')?.textContent,prompt);
 assert.equal(doc.querySelector('.conversation-history')!.textContent!.split(prompt).length-1,1);
 assert.doesNotMatch(doc.body.textContent!,/Request refused|Unable to answer|did not finish|Retry/);
 assert.equal(doc.querySelector('.work'),null,'there was no recorded work to claim');
 assert.ok(doc.querySelector('[aria-label="Copy answer"]'),'question can be copied');
 assert.equal(claimsText(answer(),{value:()=>undefined,quote:()=>undefined},[]),prompt);
});

test('embedded clarification question and choices preserve server wording and consequences',()=>{
 const data=answer();data.question={text:'Which measure should I use?',options:[
  {id:'passengers',label:'Rail passengers',consequence:'Use the held passenger series.'},
  {id:'freight',label:'Rail freight',consequence:'Use the held freight series.'}]};
 data.limitations=['Network length is not held.'];
 const doc=new JSDOM(renderToStaticMarkup(<Answer answer={data}/>)).window.document;
 assert.equal(doc.querySelector('.question-card strong')?.textContent,data.question.text);
 for(const option of data.question.options){assert.ok(doc.body.textContent!.includes(option.label));assert.ok(doc.body.textContent!.includes(option.consequence));}
 assert.ok(doc.body.textContent!.includes(data.limitations[0]));
 assert.doesNotMatch(doc.body.textContent!,/Request refused/);
 assert.ok(claimsText(data,{value:()=>undefined,quote:()=>undefined},[]).includes('Rail freight'));
});

test('typed question takes precedence and stored alternatives remain available',()=>{
 const parts=structuredClone(recorded) as ShellPart[];
 parts.splice(1,0,{type:'data-question',id:'q',data:question},
  {type:'data-suggestions',id:'sg',data:{kind:'ask_patch',items:[alternative]}});
 const doc=render(parts);
 assert.equal(doc.querySelectorAll('.question-card').length,1);
 assert.ok(doc.body.textContent!.includes(question.text));
 assert.ok(!doc.body.textContent!.includes(prompt),'typed clarification replaces the legacy question wording');
 assert.ok(doc.body.textContent!.includes(alternative.label));
 assert.doesNotMatch(doc.body.textContent!,/Request refused|Unable to answer|did not finish|Checked 0/);
});

test('refusal uses its recorded reason and coverage without an empty lead-in or retry',()=>{
 const data=answer();data.answerType='refusal';data.limitations=['Rail-network length is not held.'];
 data.coverage=[{scope:'Austria',state:'not_covered',detail:'Passenger statistics are available.',fetchCandidates:[]}];
 const parts=structuredClone(recorded) as ShellPart[];parts[0]={...parts[0],type:'data-answer',data};
 const doc=render(parts);
 assert.equal(doc.body.textContent!.split(data.limitations[0]).length-1,1);
 assert.ok(doc.body.textContent!.includes('Passenger statistics are available.'));
 assert.doesNotMatch(doc.body.textContent!,/Request refused|did not finish|Checked 0|Retry/);
});

test('a clarification carried by a structured limitation appears once without a stopped preamble',()=>{
 const data=answer();data.limitations=[];
 data.limitation={version:'statistics-limitation/2',code:'NO_EVIDENCE',reason:'no_accepted_statistics',message:'Which native series should I use?'};
 const doc=new JSDOM(renderToStaticMarkup(<Answer answer={data}/>)).window.document;
 assert.equal(doc.querySelector('.question-card strong')?.textContent,data.limitation.message);
 assert.equal(doc.body.textContent!.split(data.limitation.message).length-1,1);
 assert.doesNotMatch(doc.body.textContent!,/Statistics could not run|Analysis stopped/);
});

test('a clarification with independent answer content retains both the claim and its one question',()=>{
 const data=answer();data.claims=[{id:'context',text:'The held series covers passenger traffic.',valueRefs:[],evidenceIds:[],
  relation:'observed',quoteRefs:[],corroboratedBy:[],independence:null}];
 const parts=structuredClone(recorded) as ShellPart[];parts[0]={...parts[0],type:'data-answer',data};
 parts.splice(1,0,{type:'data-question',id:'q',data:question});
 const doc=render(parts);
 assert.equal(doc.querySelectorAll('.question-card').length,1);
 assert.equal(doc.querySelector('.answer-summary')?.textContent,data.claims[0].text);
 assert.ok(!doc.body.textContent!.includes(prompt));
});
