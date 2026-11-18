import './__tests__/dom';
import React,{act} from 'react';
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync,readdirSync} from 'node:fs';
import {JSDOM} from 'jsdom';
import {createRoot} from 'react-dom/client';
import {renderToStaticMarkup} from 'react-dom/server';
import {Dock} from './Dock';
import {Composer} from './Composer';
import {Feedback} from './Feedback';
import {createBoardStore} from '../board/store';
import {chatFixture} from './__tests__/fixture';
import {answer as genericAnswer,bindings as genericBindings} from '../board/__tests__/fixtures';
import {Gaps} from './Gaps';
import {answerBindings as bind,summaryFromNotes} from './answer-model';
import {Interpretation} from './Interpretation';
import {action} from '../stream/agentic-fixtures';

const fixture=chatFixture();
function store(complete=true){const s=createBoardStore({reportId:'chat'});s.getState().applyUserMessage({id:'u',text:'Compare passengers in Austria and Hungary, 2010–2020.',runId:'run'});for(const p of fixture.parts.filter(p=>complete||!['data-answer','data-run'].includes(p.type)))s.getState().applyPart(p,'run');return s;}
function doc(){return new JSDOM(renderToStaticMarkup(<Dock store={store()} answerBindings={fixture.bindings}/>)).window.document;}
async function mount(fn:(host:HTMLElement,render:(node:React.ReactNode)=>Promise<void>)=>Promise<void>){
 const dom=new JSDOM('<div id="root"></div>',{url:'https://example.org',pretendToBeVisual:true}), saved=Object.getOwnPropertyDescriptors(globalThis);
 const globals={window:dom.window,document:dom.window.document,HTMLElement:dom.window.HTMLElement,Element:dom.window.Element,Node:dom.window.Node,CustomEvent:dom.window.CustomEvent,MutationObserver:dom.window.MutationObserver,getComputedStyle:dom.window.getComputedStyle,IS_REACT_ACT_ENVIRONMENT:true,requestAnimationFrame:(f:()=>void)=>setTimeout(f,0),cancelAnimationFrame:clearTimeout};
 Object.assign(globalThis,globals);const host=document.getElementById('root')!,root=createRoot(host);
 try{await fn(host,async n=>{await act(async()=>root.render(n));});}finally{await act(async()=>root.unmount());dom.window.close();for(const k of Object.keys(globals)){if(saved[k])Object.defineProperty(globalThis,k,saved[k]);else Reflect.deleteProperty(globalThis,k);}}
}
const delay=(ms:number)=>new Promise(r=>setTimeout(r,ms));
function button(host:ParentNode,label:string){const b=[...host.querySelectorAll('button')].find(b=>b.getAttribute('aria-label')===label||b.textContent===label);assert.ok(b,`button ${label}`);return b;}

test('P2-1: recorded Austria–Hungary answer has at most three sentences and bound, grouped endpoints',()=>{
 const d=doc(),body=d.querySelector('.answer-summary');assert.ok(body,'short summary');assert.match(body.textContent!,/239,974/);assert.match(body.textContent!,/191,272/);
 assert.ok((body.textContent!.match(/[.!?](?:\s|$)/g)??[]).length<=3);assert.doesNotMatch(body.textContent!,/THS_PAS|AT:|\b\d{5,}\b/);
 assert.ok(body.querySelectorAll('button.value-chip[data-value-ref]').length>=2);
});
test('P2-1b: a suppressed end value is stated as missing, never read as a quantity',()=>{
 const body=doc().querySelector('.answer-summary')!.textContent!;
 assert.doesNotMatch(body,/to Suppressed/);assert.match(body,/Hungary: 140,398 thousand passengers in 2010; no published value for 2020\./);
});
test('P2-2: six suppression cells form one honest gap callout',()=>{const d=doc();assert.equal(d.querySelectorAll('.gap-callout').length,1);assert.match(d.querySelector('.gap-callout')!.textContent!,/Hungary, 2015–2020: Eurostat suppressed these values\./);assert.doesNotMatch(d.body.textContent!,/Searched; nothing matched/);});
test('P2-3: work opens during stream, closes 600 ms after answer and stays closed on reopen',async t=>{
 t.mock.timers.enable({apis:['setTimeout']});const s=store(false);
 await mount(async(host,render)=>{await render(<Dock store={s} answerBindings={fixture.bindings}/>);const trigger=()=>host.querySelector<HTMLButtonElement>('.work-trigger')!;assert.equal(trigger()?.getAttribute('aria-expanded'),'true');
 await act(async()=>{for(const p of fixture.parts.filter(p=>['data-answer','data-run'].includes(p.type)))s.getState().applyPart(p,'run');});
 await act(async()=>t.mock.timers.tick(599));assert.equal(trigger().getAttribute('aria-expanded'),'true');await act(async()=>t.mock.timers.tick(1));assert.equal(trigger().getAttribute('aria-expanded'),'false');
 assert.equal(document.getElementById(trigger().getAttribute('aria-controls')!)!.hidden,true);await render(<Dock key="reopened" store={s}/>);assert.equal(trigger().getAttribute('aria-expanded'),'false');});s.dispose();
});
test('P2-3b: explicit opening is preserved when the answer arrives',async t=>{t.mock.timers.enable({apis:['setTimeout']});const s=store(false);await mount(async(host,render)=>{
 await render(<Dock store={s}/>);const b=host.querySelector<HTMLButtonElement>('.work-trigger')!;assert.ok(b);await act(async()=>b.click());await act(async()=>b.click());await act(async()=>{for(const p of fixture.parts.filter(p=>p.type==='data-answer'))s.getState().applyPart(p,'run');});await act(async()=>t.mock.timers.tick(1000));assert.equal(b.getAttribute('aria-expanded'),'true');});s.dispose();});
test('P2-4: checked table retains all 22 cells, citations and binding resolution',()=>{let reads=0;const d=new JSDOM(renderToStaticMarkup(<Dock store={store()} answerBindings={{...fixture.bindings,value:r=>{reads++;return fixture.bindings.value(r);}}}/>)).window.document;
 const rows=d.querySelectorAll('.checked-values tbody tr');assert.equal(rows.length,22);assert.ok(reads>=16);assert.equal([...rows].filter(r=>r.querySelector('.citation-chip')).length,22);assert.match(d.querySelector('.checked-values')!.textContent!,/Suppressed/);});
test('P2-5: reading appears once, inside the ordered work timeline',()=>{const d=doc();assert.equal((d.body.textContent!.match(/Understood as:/g)??[]).length,1);assert.match(d.querySelector('.work-timeline')?.tagName??'',/OL/);assert.ok(d.querySelector('.work-timeline .ask-understood'));assert.equal(d.querySelector('.source-list'),null);assert.equal(d.querySelector('.progress-line'),null);});
test('P2-6: terminal line gives the partial reason and never says Completed',()=>{const d=doc();assert.match(d.querySelector('.run-status')!.textContent!,/Partial:.*6.*suppressed/i);assert.doesNotMatch(d.body.textContent!,/Completed/);});

test('P3-1/P3-2: icon toggles, reason dialog, Escape keeps dislike, Send preserves pinned versions, second click withdraws',async()=>{
 const s=store(),requests:any[]=[];s.getState().setDisplayed('w1',1);await mount(async(host,render)=>{await render(<Feedback store={s} run="run" send={async r=>{requests.push(r);return {...r,feedback_id:String(requests.length),created_at:new Date().toISOString()} as never;}}/>);
 const dislike=button(host,'Dislike');assert.ok(dislike.querySelector('svg'));assert.equal(dislike.getAttribute('aria-pressed'),'false');assert.ok(dislike.getAttribute('title')||dislike.getAttribute('aria-describedby'));
 await act(async()=>dislike.click());assert.equal(dislike.getAttribute('aria-pressed'),'true');let dialog=document.querySelector('[role="dialog"]');assert.ok(dialog);assert.equal(dialog.getAttribute('aria-label'),'Why?');assert.equal(dialog.querySelectorAll('.reason-chip').length,6);
 await act(async()=>button(dialog!,'Wrong number').click());await act(async()=>button(dialog!,'Send').click());assert.deepEqual(requests.at(-1).reason_tags,['wrong_number']);assert.equal(requests.at(-1).widget_versions_shown[0].version,1);
 await act(async()=>dislike.click());assert.equal(requests.at(-1).polarity,'cleared');await act(async()=>dislike.click());
 await act(async()=>document.dispatchEvent(new window.KeyboardEvent('keydown',{key:'Escape',bubbles:true})));assert.equal(document.querySelector('[role="dialog"]'),null);assert.equal(dislike.getAttribute('aria-pressed'),'true');});s.dispose();
});
test('P3-3: value preview opens after focus delay and duplicates facts in its accessible name',async()=>{await mount(async(host,render)=>{await render(<Dock store={store()} answerBindings={fixture.bindings}/>);const chip=host.querySelector<HTMLButtonElement>('.answer-summary .value-chip')!;assert.ok(chip);assert.match(chip.getAttribute('aria-label')!,/239,974.*Austria.*2010.*Eurostat/);
 await act(async()=>chip.focus());assert.equal(document.querySelector('.hover-card'),null);await act(async()=>delay(330));assert.ok(document.querySelector('.hover-card'));assert.match(document.querySelector('.hover-card')!.textContent!,/Eurostat/);});});
test('P3-4: every external anchor in conversation/evidence/stream is a chip',()=>{for(const dir of ['conversation','evidence','stream']){const base=new URL(`../${dir}/`,import.meta.url);for(const f of readdirSync(base,{recursive:true}).filter(f=>String(f).endsWith('.tsx')&&!String(f).includes('test'))){const text=readFileSync(new URL(String(f),base),'utf8');for(const a of text.matchAll(/<a\s[^>]*>/g))assert.match(a[0],/className="[^"]*external-chip/,`${dir}/${f}`);}}});
test('P3-5: Copy uses only summary text with numbered source footnotes',async()=>{const old=Object.getOwnPropertyDescriptor(globalThis,'navigator');let copied='';Object.defineProperty(globalThis,'navigator',{configurable:true,value:{clipboard:{writeText:async(s:string)=>{copied=s;}}}});
 try{await mount(async(host,render)=>{await render(<Dock store={store()} answerBindings={fixture.bindings}/>);await act(async()=>button(host,'Copy answer').click());assert.match(copied,/239,974/);assert.match(copied,/\[1\].*Eurostat.*Rail passengers by country/);assert.doesNotMatch(copied,/Checked values|Understood as|THS_PAS/);assert.match(host.textContent!,/Copied/);assert.equal(host.querySelectorAll('[role="status"]').length,1,'conversation has one polite status surface');});}finally{if(old)Object.defineProperty(globalThis,'navigator',old);else Reflect.deleteProperty(globalThis,'navigator');}});
test('P3 composer: selection says About, grows from one row, Stop keeps the draft',async()=>{const s=store(false);s.getState().select({widgetId:'w1',version:1});let stopped='';await mount(async(host,render)=>{await render(<Composer store={s} onStop={async r=>{stopped=r;}}/>);assert.match(host.textContent!,/About: Rail passengers/);assert.doesNotMatch(host.textContent!,/whole widget|v1/);assert.equal(host.querySelector('textarea')!.rows,1);const stop=button(host,'Stop');assert.ok(stop.querySelector('svg'));await act(async()=>stop.click());assert.equal(stopped,'run');});s.dispose();});

test('P2 mixed turns retain their answer and gap callouts alongside one question',()=>{
 const s=store();s.getState().applyPart({type:'data-question',id:'q',data:{questionId:'choice',text:'Which period?',options:[{id:'one',label:'Common period',consequence:'Both countries'},{id:'two',label:'Full period',consequence:'Includes gaps'}],allowFreeText:true,targetWidgetId:null}},'run');
 const d=new JSDOM(renderToStaticMarkup(<Dock store={s}/>)).window.document;assert.ok(d.querySelector('.answer-card'));assert.ok(d.querySelector('.gap-callout'));assert.equal(d.querySelectorAll('.question-card').length,1);assert.match(d.querySelector('.answer-summary')!.textContent!,/239,974/);s.dispose();
});
test('P2 disjoint typed gap ranges are preserved without inventing a continuous period',()=>{
 const item=structuredClone(fixture.answer.coverage[0]);item.gap!.ranges=[{from:'2015',to:'2016'},{from:'2018',to:'2018'}];item.gap!.cells=item.gap!.cells.filter(c=>['2015','2016','2018'].includes(c.period));
 const d=new JSDOM(renderToStaticMarkup(<Gaps coverage={[item]}/>)).window.document;assert.match(d.body.textContent!,/2015–2016, 2018/);assert.doesNotMatch(d.querySelector('strong')!.textContent!,/2015–2018/);assert.equal(d.querySelectorAll('tbody tr').length,3);
});
test('P3 Copy also resolves template-only answers and adds source footnotes',async()=>{
 const old=Object.getOwnPropertyDescriptor(globalThis,'navigator');let copied='';Object.defineProperty(globalThis,'navigator',{configurable:true,value:{clipboard:{writeText:async(s:string)=>{copied=s;}}}});
 const s=createBoardStore({reportId:'generic'});s.getState().applyPart({type:'data-answer',id:'a',data:genericAnswer()},'run');
 try{await mount(async(host,render)=>{await render(<Dock store={s} answerBindings={genericBindings}/>);assert.equal(button(host,'Copy answer').disabled,false);await act(async()=>button(host,'Copy answer').click());assert.match(copied,/3\.000000000001 euro/);assert.match(copied,/\[1\] Stored source/);assert.doesNotMatch(copied,/\{v1\}/);});}finally{s.dispose();if(old)Object.defineProperty(globalThis,'navigator',old);}
});
test('P3 clipboard denial is visible, and More opens checked values by keyboard',async()=>{
 const old=Object.getOwnPropertyDescriptor(globalThis,'navigator');Object.defineProperty(globalThis,'navigator',{configurable:true,value:{clipboard:{writeText:async()=>{throw Error('denied');}}}});
 try{await mount(async(host,render)=>{await render(<Dock store={store()} answerBindings={fixture.bindings}/>);await act(async()=>button(host,'Copy answer').click());assert.match(host.textContent!,/Copy failed/);await act(async()=>button(host,'More answer actions').click());const menu=host.querySelector('[role="menu"]')!;assert.ok(menu);assert.ok(document.activeElement===menu.querySelector('button'),'opening More focuses its first item');await act(async()=>button(menu,'Show checked values').click());assert.equal(host.querySelector('.work-trigger')!.getAttribute('aria-expanded'),'true');assert.equal(host.querySelector('.checked-values')!.closest('details')!.open,true);});}finally{if(old)Object.defineProperty(globalThis,'navigator',old);}
});
test('P2 late failure opens work; cancellation stops the running presentation',async()=>{
 const s=store(false);await mount(async(host,render)=>{await render(<Dock store={s}/>);await act(async()=>{s.getState().applyPart({type:'data-error',id:'err',data:{code:'TIMEOUT',message:'Catalogue unavailable.',scope:'run',affectedIds:[],retryable:true,retryAction:null,traceRef:'fixture'}},'run');s.getState().applyPart({type:'data-run',id:'end',data:{status:'failed',widgetIds:[],finishReason:'error',latencyMs:1000,firstWidgetMs:null,spendMicros:null,budget:'reserved'}},'run');});assert.equal(host.querySelector('.work-trigger')!.getAttribute('aria-expanded'),'true');assert.match(host.querySelector('.run-status')!.textContent!,/Failed: Catalogue unavailable/);assert.equal(host.querySelector('[aria-label="Stop"]'),null);});s.dispose();
});
test('P2 opening during the 600 ms settling window cancels automatic collapse',async t=>{t.mock.timers.enable({apis:['setTimeout']});const s=store(false);await mount(async(host,render)=>{await render(<Dock store={s}/>);await act(async()=>s.getState().applyPart(fixture.parts.find(p=>p.type==='data-answer')!,'run'));await act(async()=>t.mock.timers.tick(300));const b=host.querySelector<HTMLButtonElement>('.work-trigger')!;await act(async()=>b.click());await act(async()=>b.click());await act(async()=>t.mock.timers.tick(300));assert.equal(b.getAttribute('aria-expanded'),'true');});s.dispose();});
test('P2 bound lookups reject a foreign result handle and mismatched annotation values',()=>{const value=fixture.answer.claims[0].valueRefs[0];assert.equal(bind([fixture.widget]).value({...value,handle:'foreign'}),undefined);const changed=structuredClone(fixture.widget);changed.renderTables.annotations[0].values._vw_last_value='999';assert.ok(!summaryFromNotes(fixture.answer,[changed],fixture.bindings).some(s=>s.some(p=>p.kind==='text'&&p.text.includes('Austria'))));});
test('P2 assumption confirmations remain text; genuine alternatives retain their stored actions',()=>{
 const d=new JSDOM(renderToStaticMarkup(<Interpretation reportId="chat" interpretation={{assumptions:{items:[{id:'annual',text:'Using annual frequency.',material:true,alternatives:[{id:'keep',label:'Keep annual frequency',consequence:'',action},{id:'change',label:'Use another held period',consequence:'Rechecks coverage',action}]}]}}}/>)).window.document;
 assert.match(d.body.textContent!,/Using annual frequency/);assert.ok(![...d.querySelectorAll('button')].some(b=>b.textContent==='Keep annual frequency'));assert.ok([...d.querySelectorAll('button')].some(b=>b.textContent?.includes('Use another held period')));
});
test('P2 passage-only search details remain inside Work and the history does not duplicate live announcements',()=>{
 const s=createBoardStore({reportId:'passage'}),a=genericAnswer();a.claims=[];a.widgetRefs=[];a.coverage=[{scope:'Documents',state:'not_observed',detail:'No matching passage.\n\nSearch details:\nChecked the held documents.',fetchCandidates:[]}];s.getState().applyPart({type:'data-answer',id:'a',data:a},'run');
 const d=new JSDOM(renderToStaticMarkup(<Dock store={s}/>)).window.document;
 assert.match(d.querySelector('.work-body')!.textContent!,/Checked the held documents/);assert.equal(d.querySelector('[role="log"]')!.getAttribute('aria-live'),'off');s.dispose();
});
test('P3 template-only value chips keep binding and source actions',async()=>{
 const s=createBoardStore({reportId:'generic'});s.getState().applyPart({type:'data-answer',id:'a',data:genericAnswer()},'run');let opened='';
 await mount(async(host,render)=>{await render(<Dock store={s} answerBindings={genericBindings} onEvidence={id=>{opened=id;}}/>);const chip=host.querySelector<HTMLButtonElement>('.answer-card button.value-chip[data-value-ref]');assert.ok(chip);assert.match(chip.getAttribute('aria-label')!,/Exact value: 3\.000000000001/);await act(async()=>chip.click());assert.equal(opened,genericAnswer().claims[0].evidenceIds[0]);});s.dispose();
});
