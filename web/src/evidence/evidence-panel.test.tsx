import test from 'node:test';
import assert from 'node:assert/strict';
import React, {act} from 'react';
import {createRoot} from 'react-dom/client';
import {JSDOM} from 'jsdom';
import {EvidencePanel} from './EvidencePanel';
import {EvidenceContext,EvidenceSlot} from './context';

const capture={publisher:'Eurostat',title:'rail_pa_total',requested_uri:'https://example.org/rail',captured_at:'2026-11-16T20:12:45.732864+00:00',
 record_id:'record-private-id',reading_id:'reading-private-id',fetch_id:'fetch-private-id',artifact_available:true,
 observation:{geo:'AT',period_key:'2010',value_num:'239974',unit:'THS_PAS',status:'observed',metric:'rail.passengers'}};
function setup(){const dom=new JSDOM('<button id="trigger">Source</button><button id="board">Board control</button><div id="root"></div>',{url:'https://example.org'});
 Object.assign(globalThis,{window:dom.window,document:dom.window.document,HTMLElement:dom.window.HTMLElement,IS_REACT_ACT_ENVIRONMENT:true});
 const root=createRoot(document.getElementById('root')!),node=document.getElementById('root')!,trigger=document.getElementById('trigger')!;
 trigger.focus();return {root,node,trigger,close:async()=>{await act(async()=>root.unmount());dom.window.close();}};}

test('P6 region focuses its heading, leaves the board usable and Escape returns to opener',async()=>{
 const ui=setup();let closed=0;
 try{await act(async()=>ui.root.render(<EvidencePanel data={{captures:[capture]}} onClose={()=>{closed++;ui.root.render(null);}}/>));
 assert.ok(ui.node.querySelector('[role="region"][aria-label="Evidence"]'));
 assert.equal(ui.node.querySelector('[role="dialog"], [aria-modal], .inspector-scrim'),null);
 assert.equal(document.activeElement,ui.node.querySelector('h2'));
 const board=document.getElementById('board')!;board.focus();assert.equal(document.activeElement,board);
 await act(async()=>window.dispatchEvent(new window.KeyboardEvent('keydown',{key:'Escape',bubbles:true})));
 assert.equal(closed,1);assert.equal(document.activeElement,ui.trigger);
 }finally{await ui.close();}
});
test('P6 value/source cards format words and UTC dates, ids live in one technical disclosure',async()=>{
 const ui=setup();try{await act(async()=>ui.root.render(<EvidencePanel data={{captures:[capture]}} onClose={()=>{}}/>));
 assert.match(ui.node.textContent!,/Austria · 2010/);assert.match(ui.node.textContent!,/239,974/);
 assert.match(ui.node.textContent!,/thousand passengers/);assert.match(ui.node.textContent!,/Observed/);
 assert.match(ui.node.textContent!,/16 Nov 2026, 20:12 UTC/);assert.doesNotMatch(ui.node.textContent!,/2026-11-16T|THS_PAS/);
 const details=[...ui.node.querySelectorAll('details')].filter(d=>d.querySelector('summary')?.textContent==='Technical details');
 assert.equal(details.length,1);assert.ok(details[0].textContent?.includes('record-private-id'));
 assert.equal(ui.node.querySelector('a.external-chip')?.textContent,'At publisher');
 assert.match(ui.node.querySelector('a')?.getAttribute('aria-label')??'',/At publisher.*Eurostat/);
 assert.doesNotMatch(ui.node.textContent!,/https?:\/\//);
 }finally{await ui.close();}
});
test('P6 several sources drill into one source and Back restores the list',async()=>{
 const ui=setup();try{await act(async()=>ui.root.render(<EvidencePanel data={{captures:[capture,{...capture,publisher:'Second publisher',record_id:'second'}]}} onClose={()=>{}}/>));
 const rows=ui.node.querySelectorAll<HTMLButtonElement>('.evidence-source-choice');assert.equal(rows.length,2);
 await act(async()=>rows[1].click());assert.match(ui.node.textContent!,/Second publisher/);
 assert.equal(ui.node.querySelectorAll('.evidence-value').length,1);
 const back=[...ui.node.querySelectorAll('button')].find(b=>b.textContent==='All sources');assert.ok(back);
 await act(async()=>back.click());assert.equal(ui.node.querySelectorAll('.evidence-source-choice').length,2);
 }finally{await ui.close();}
});
test('P6 copy citation uses structured source metadata and reports clipboard failure',async()=>{
 const ui=setup();let copied='';Object.defineProperty(globalThis,'navigator',{configurable:true,value:{clipboard:{writeText:async(text:string)=>{copied=text;}}}});
 try{await act(async()=>ui.root.render(<EvidencePanel data={{captures:[capture]}} onClose={()=>{}}/>));
 const copy=[...ui.node.querySelectorAll('button')].find(b=>b.textContent==='Copy citation');assert.ok(copy);
 await act(async()=>copy.click());assert.match(copied,/Eurostat/);assert.match(copied,/239,974/);
 (navigator.clipboard.writeText as any)=async()=>{throw Error('denied');};await act(async()=>copy.click());assert.match(ui.node.textContent!,/could not be copied/i);
 }finally{await ui.close();}
});

test('P6 Escape inside evidence does not also dismiss the mobile conversation',async()=>{
 const ui=setup();let outerClosed=0,closed=0;const outer=()=>{outerClosed++;};window.addEventListener('keydown',outer);
 try{await act(async()=>ui.root.render(<EvidencePanel data={{captures:[capture]}} onClose={()=>{closed++;}}/>));
 await act(async()=>ui.node.querySelector('h2')!.dispatchEvent(new window.KeyboardEvent('keydown',{key:'Escape',bubbles:true})));
 assert.equal(closed,1);assert.equal(outerClosed,0);
 }finally{window.removeEventListener('keydown',outer);await ui.close();}
});
test('P6 leaving the conversation slot clears its evidence session',async()=>{
 const ui=setup();let closed=0;
 try{await act(async()=>ui.root.render(<React.StrictMode><EvidenceContext.Provider value={{inspection:{captures:[capture]},close:()=>{closed++;}}}><EvidenceSlot><button>Conversation</button></EvidenceSlot></EvidenceContext.Provider></React.StrictMode>));
 assert.equal(closed,0);
 await act(async()=>ui.root.render(null));assert.equal(closed,1);
 }finally{await ui.close();}
});

test('P6 StrictMode keeps focus on the heading until the panel actually closes',async()=>{
 const ui=setup();try{await act(async()=>ui.root.render(<React.StrictMode><EvidencePanel data={{captures:[capture]}} onClose={()=>{}}/></React.StrictMode>));
 assert.equal(document.activeElement?.tagName,'H2');
 await act(async()=>ui.root.render(null));assert.equal(document.activeElement?.id,ui.trigger.id);
 }finally{await ui.close();}
});
