// Headless acceptance harness: recorded cells, scripted SSE, no model calls.
import React from 'react';
import {createRoot} from 'react-dom/client';
import {createBoardStore} from '../board/store';
import {Dock} from './Dock';
import {readStream} from '../stream/transport';
import {getThemeStore} from '../design/theme-store';
import type {ShellPart} from '../board/types';
const root=createRoot(document.getElementById('root')!);
let store=createBoardStore({reportId:'chat'}),saved:ShellPart[]=[];
const opened:unknown[]=[],feedback:unknown[]=[],stopped:string[]=[];
const draw=()=>root.render(<main className="chat-proof"><header><h1>Rail passengers</h1><p>Recorded Eurostat fixture · scripted stream</p></header><Dock key={generation} store={store} onEvidence={id=>opened.push(id)} onBoundValue={s=>opened.push(s)} onSend={async()=>{}} onStop={async run=>{stopped.push(run);}}
 onFeedback={async r=>{feedback.push(r);return {...r,feedback_id:String(feedback.length),created_at:new Date().toISOString(),conversation_id:'chat',message_id:'answer',workspace_id:'fixture',user_id:'fixture',target_kind:'message',target_id:'answer'};}}/></main>);
let generation=0;
Object.assign(window,{chatProof:{opened,feedback,stopped,async start(){store.getState().applyUserMessage({id:'u',runId:'run',text:'Passengers in Austria and Hungary, 2010–2020'});draw();
 await readStream(await fetch('/events'),0,async(p,seq)=>{saved.push({...p,seq});store.getState().applyPart({...p,seq},'run');});},
 reopen(){store.dispose();store=createBoardStore({reportId:'chat'});store.getState().applyUserMessage({id:'u',runId:'run',text:'Passengers in Austria and Hungary, 2010–2020'});for(const p of saved)store.getState().applyPart(p,'run');generation++;draw();},
 theme(theme:'light'|'dark'){getThemeStore().setTheme(theme);},dispose(){root.unmount();store.dispose();}}});
