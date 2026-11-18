import React from 'react';
import {createRoot} from 'react-dom/client';
import {Dock} from '../Dock';
import {createBoardStore} from '../../board/store';
import type {ClientStreamPart} from '../../generated/contracts';
import {hungaryAnswer,linkedAnswer,action,returnAction,reportId,webView,webReceipt} from './summary-fixture';

const root=createRoot(document.getElementById('root')!);
let store=createBoardStore({reportId}),epoch=0;
const saved:{part:ClientStreamPart;run:string}[]=[],sent:string[]=[];
function append(answer:ReturnType<typeof hungaryAnswer>,run:string){
 const part:ClientStreamPart={type:'data-answer',id:`answer-${run}`,data:answer};saved.push({part,run});store.getState().applyPart(part,run);
}
function draw(){root.render(<main className="summary-proof"><header><h1>Rail passengers: Hungary</h1><p>Scripted summary and gap offers · synthetic test data</p><button onClick={reopen}>Reopen saved answer</button></header><Dock key={epoch} store={store}
 onApplyAskPatch={async r=>{sent.push(r.action.patchRef);append(r.action.patchRef===action.patchRef?linkedAnswer():hungaryAnswer(),`followup-${sent.length}`);}}
 onEvidence={()=>{}} onReadWebSearch={async()=>webView} onWebSearch={async()=>webReceipt}/></main>);}
function reopen(){store.dispose();store=createBoardStore({reportId});for(const {part,run} of JSON.parse(JSON.stringify(saved)))store.getState().applyPart(part,run);epoch++;draw();}
append(hungaryAnswer(),'original');draw();
Object.assign(window,{summaryProof:{sent,returnRef:returnAction.patchRef}});
