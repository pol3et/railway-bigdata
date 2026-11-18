import './__tests__/dom';
import React,{act} from 'react';
import {createRoot} from 'react-dom/client';
import {renderToStaticMarkup} from 'react-dom/server';
import test from 'node:test';
import assert from 'node:assert/strict';
import {JSDOM} from 'jsdom';
import {Answer} from './cards/Answer';
import {Dock} from './Dock';
import {createBoardStore} from '../board/store';
import {chatFixture} from './__tests__/fixture';
import {hungaryAnswer,linkedAnswer,action,commonAction,returnAction,reportId,evidenceId,webView,webReceipt,webOfferId} from './__tests__/summary-fixture';

const sources=[{number:1,publisher:'Eurostat',title:'Rail passengers',edition:'2026',evidenceIds:[evidenceId]}];
const doc=(node:React.ReactNode)=>new JSDOM(renderToStaticMarkup(node)).window.document;
async function mount(fn:(host:HTMLElement,render:(node:React.ReactNode)=>Promise<void>)=>Promise<void>){
 const dom=new JSDOM('<div id="root"></div>',{url:'https://example.org',pretendToBeVisual:true}),saved=Object.getOwnPropertyDescriptors(globalThis);
 const globals={window:dom.window,document:dom.window.document,HTMLElement:dom.window.HTMLElement,Element:dom.window.Element,Node:dom.window.Node,CustomEvent:dom.window.CustomEvent,MutationObserver:dom.window.MutationObserver,getComputedStyle:dom.window.getComputedStyle,IS_REACT_ACT_ENVIRONMENT:true,requestAnimationFrame:(f:()=>void)=>setTimeout(f,0),cancelAnimationFrame:clearTimeout};
 Object.assign(globalThis,globals);const host=document.getElementById('root')!,root=createRoot(host);
 try{await fn(host,async n=>{await act(async()=>root.render(n));});}finally{await act(async()=>root.unmount());dom.window.close();for(const k of Object.keys(globals)){if(saved[k])Object.defineProperty(globalThis,k,saved[k]);else Reflect.deleteProperty(globalThis,k);}}
}
function button(host:ParentNode,label:string){const b=[...host.querySelectorAll('button')].find(b=>b.textContent?.includes(label));assert.ok(b,`button: ${label}`);return b;}

test('S1: resolved summary wins over notes, preserves numeric text and makes only values/citations chips',()=>{
 const legacy=chatFixture(),a={...legacy.answer,summary:hungaryAnswer().summary};
 const d=doc(<Answer answer={a} widgets={[legacy.widget]} sources={sources}/>),p=d.querySelector('.answer-summary')!;
 assert.equal(p.textContent,'For Hungary, rail passengers was 145,500.125 thousand passengers in 2014.1');
 assert.equal(p.querySelectorAll('.value-chip').length,1);assert.equal(p.querySelector('.value-chip')!.textContent,'145,500.125');
 assert.equal(p.querySelectorAll('.citation-chip').length,1);assert.match(p.querySelector('.value-chip')!.getAttribute('aria-label')!,/Hungary.*2014/);
 assert.doesNotMatch(p.textContent!,/https?:|THS_PAS|result-hu|00000000/);
});
test('S2: resolved numeric and citation chips open their stored evidence without widget bindings',async()=>{await mount(async(host,render)=>{
 let opened='';await render(<Answer answer={hungaryAnswer()} sources={sources} onEvidence={id=>{opened=id;}}/>);
 await act(async()=>host.querySelector<HTMLButtonElement>('.answer-summary .value-chip')!.click());assert.equal(opened,evidenceId);opened='';
 await act(async()=>host.querySelector<HTMLButtonElement>('.answer-summary .citation-chip')!.click());assert.equal(opened,evidenceId);
});});
test('S3: old answers still use note summaries; explicit empty and server fallback summaries do not use notes',()=>{
 const f=chatFixture();assert.match(doc(<Answer answer={f.answer} widgets={[f.widget]}/>).querySelector('.answer-summary')!.textContent!,/Austria: 239,974/);
 const summary=hungaryAnswer().summary!;summary.source='fallback';assert.match(doc(<Answer answer={{...f.answer,summary}} widgets={[f.widget]}/>).querySelector('.answer-summary')!.textContent!,/^For Hungary/);
 summary.sentences=[];assert.equal(doc(<Answer answer={{...f.answer,summary}} widgets={[f.widget]}/>).querySelector('.answer-summary')!.textContent,'');
});
test('G1: each gap owns a labelled offer group with source definition, common years, and icon-labelled actions',()=>{
 const d=doc(<Answer answer={hungaryAnswer()} reportId={reportId} onApplyAskPatch={()=>{}}/>),g=d.querySelector('.gap-callout [role="group"]');assert.ok(g);
 assert.match(g.getAttribute('aria-label')!,/Hungary.*2015–2020/);assert.equal(g.querySelectorAll('button').length,3);
 assert.match(g.textContent!,/Interurban passengers, in million passengers/);assert.match(g.textContent!,/shared years 2010–2014/);assert.ok(g.querySelectorAll('svg').length>=3);
 assert.doesNotMatch(g.textContent!,/00000000|ksh-interurban|eurostat-passengers|consent/);assert.equal(d.querySelector('.web-search-panel'),null);
});
test('G2: native offers send the exact stored actions and retain the original answer',async()=>{await mount(async(host,render)=>{
 const sent:unknown[]=[];await render(<Answer answer={hungaryAnswer()} reportId={reportId} sources={sources} onApplyAskPatch={r=>{sent.push(r);}}/>);
 await act(async()=>button(host,"See Hungary in KSH's own unit").click());assert.deepEqual(sent,[{reportId,action}]);assert.match(host.querySelector('.answer-summary')!.textContent!,/^For Hungary/);
 await act(async()=>button(host,'Compare the shared years').click());assert.deepEqual(sent[1],{reportId,action:commonAction});
});});
test('G3: web consent is revealed on click and no search runs until the explicit search button',async()=>{await mount(async(host,render)=>{
 let searches=0,reads=0;await render(<Answer answer={hungaryAnswer()} reportId={reportId} onReadWebSearch={async()=>{reads++;return webView;}} onWebSearch={async(r,id,version)=>{assert.equal(r,reportId);assert.equal(id,webOfferId);assert.equal(version,1);searches++;return webReceipt;}}/>);
 assert.equal(reads,0);assert.equal(searches,0);assert.equal(host.querySelector('.web-search-panel'),null);
 await act(async()=>button(host,'Search the web for missing').click());assert.equal(reads,1);assert.equal(searches,0);assert.match(host.textContent!,/consent/);
 await act(async()=>button(host.querySelector('.web-search-panel')!,'Search the web').click());assert.equal(searches,1);assert.match(host.textContent!,/No web leads found/);
});});
test('G4: malformed stored action and unsupported offer version disable with a reason',()=>{
 const a=hungaryAnswer();a.gapOffers!.items[0].action=null;
 // Version guard protects saved payloads from a future contract, not a new wire shape.
 Reflect.set(a.gapOffers!.items[1].metadata,'version','statistics-gap-offer/2');
 const d=doc(<Answer answer={a} reportId={reportId} onApplyAskPatch={()=>{}}/>);
 assert.equal(button(d,'See Hungary').disabled,true);assert.equal(button(d,'Compare the shared').disabled,true);assert.match(d.body.textContent!,/unavailable|changed|Reopen/i);
});
test('G5: offers attach only to exact addressed gaps; common interval does not require missing years in its range',()=>{
 const a=hungaryAnswer(),other=structuredClone(a.coverage[0]);other.gap!.geo='AT';a.coverage.unshift(other);
 a.gapOffers!.items[1].metadata.geos=['HU'];const d=doc(<Answer answer={a} reportId={reportId}/>),gaps=d.querySelectorAll('.gap-callout');
 assert.equal(gaps[0].querySelectorAll('button').length,0);assert.equal(gaps[1].querySelectorAll('button').length,3);
});
test('G6: linked source shows its definition and a checked return chip',async()=>{await mount(async(host,render)=>{
 let sent:unknown;await render(<Answer answer={linkedAnswer()} reportId={reportId} onApplyAskPatch={r=>{sent=r;}}/>);
 assert.match(host.textContent!,/KSH.*Interurban passengers, in million passengers/);
 await act(async()=>button(host,'Return to original answer').click());assert.deepEqual(sent,{reportId,action:returnAction});
});});
test('S4: saved/reopened turns render the same resolved summary and offers without model/search calls',()=>{
 const answer=hungaryAnswer(),parts=[{type:'data-answer' as const,id:'a',data:answer}],saved=JSON.stringify(parts);
 const first=doc(<Answer answer={answer} reportId={reportId} sources={sources}/>);
 const reopened=doc(<Answer answer={JSON.parse(saved)[0].data} reportId={reportId} sources={sources}/>);
 assert.equal(first.querySelector('.answer-summary')!.outerHTML,reopened.querySelector('.answer-summary')!.outerHTML);
 assert.equal(first.querySelector('.coverage-list')!.textContent,reopened.querySelector('.coverage-list')!.textContent);
 assert.equal(reopened.querySelectorAll('.web-search-panel').length,0);
});
test('S5: Copy uses the same resolved summary rather than stale legacy notes',async()=>{
 const f=chatFixture(),a={...f.answer,...hungaryAnswer()},s=createBoardStore({reportId});s.getState().applyPart({type:'data-answer',id:'a',data:a},'run');
 const old=Object.getOwnPropertyDescriptor(globalThis,'navigator');let copied='';Object.defineProperty(globalThis,'navigator',{configurable:true,value:{clipboard:{writeText:async(t:string)=>{copied=t;}}}});
 try{await mount(async(host,render)=>{await render(<Dock store={s}/>);await act(async()=>host.querySelector<HTMLButtonElement>('[aria-label="Copy answer"]')!.click());assert.match(copied,/^For Hungary, rail passengers was 145,500.125 thousand passengers in 2014\./);assert.match(copied,/\[1\]/);});}finally{s.dispose();if(old)Object.defineProperty(globalThis,'navigator',old);else Reflect.deleteProperty(globalThis,'navigator');}
});
test('S6: an explicitly empty stored summary cannot copy the old claims',async()=>{
 const f=chatFixture(),a={...f.answer,summary:hungaryAnswer().summary!};a.summary.sentences=[];
 a.claims=[{...f.answer.claims[0],text:'The held source has gaps.',valueRefs:[]}];
 const s=createBoardStore({reportId});for(const p of f.parts)s.getState().applyPart(p.type==='data-answer'?{...p,data:a}:p,'run');
 try{await mount(async(host,render)=>{await render(<Dock store={s}/>);assert.equal(host.querySelector('.answer-summary')!.textContent,'');assert.equal(host.querySelector<HTMLButtonElement>('[aria-label="Copy answer"]')!.disabled,true);});}finally{s.dispose();}
});
