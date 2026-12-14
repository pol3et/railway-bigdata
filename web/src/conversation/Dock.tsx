'use client';
import React from 'react';
import {useStore} from 'zustand';
import {Feedback,type FeedbackActions} from './Feedback';
import type {Display,Segment} from '../stream/types';
import {Answer} from './cards/Answer';
import {Question} from './cards/Question';
import {Composer} from './Composer';
import {Work} from './Work';
import {AnswerActions} from './AnswerActions';
import {answerBindings,claimsText,groupSources,summaryFromNotes,summaryText} from './answer-model';
import type {BoardStore} from '../board/store';
import type {AnswerBindings,AnswerTo,SendRequest,ShellPart} from '../board/types';
import {clientAction,interpretation,type ApplyAskPatch} from '../stream/agentic';
import type {WebSearchActions} from './cards/WebSearch';
import {StatisticsSuggestions,NotApplied} from './Interpretation';
import {canRetryEnding,isCoverageEnding,terminalMessages} from './terminal';
import {FetchControl} from '../evidence/FetchStatus';
import type {FetchStatus} from '../generated/contracts';
import {RunReceipt,approvalMessage,useRunDetails,type RunDetails} from './RunReceipt';
import {Icon} from '../design/Icon';
import {useAnnouncements} from './useAnnouncements';

export type DockActions=FeedbackActions&WebSearchActions&{readRunDetails?:(run:string)=>Promise<RunDetails>;onSend?:(r:SendRequest)=>void|Promise<void>;onApplyAskPatch?:ApplyAskPatch;answerBindings?:AnswerBindings;displayFor?:(run:string)=>Display|undefined;onStop?:(run:string)=>Promise<void>;onRetry?:(run:string,report:string)=>Promise<void>;onBoundValue?:(s:Segment,run:string)=>void;onAnswer?:(r:AnswerTo)=>void|Promise<void>;onEvidence?:(id:string,run?:string)=>void;onFetch?:(r:{reportId:string;runId:string;offerId:string},s:AbortSignal)=>Promise<FetchStatus>;onFetchStatus?:(r:{reportId:string;offerId:string},s:AbortSignal)=>Promise<FetchStatus|null>};
function RetryRun({retry,disabled}:{retry:()=>Promise<void>;disabled:boolean}) {
 const lock=React.useRef(false),[pending,setPending]=React.useState(false),[error,setError]=React.useState('');
 async function send(){if(disabled||lock.current)return;lock.current=true;setPending(true);setError('');try{await retry();}catch(e){setError(e instanceof Error?e.message:'The retry could not be sent.');}finally{lock.current=false;setPending(false);}}
 return <span className="ask-chip-control"><button disabled={disabled||pending} onClick={()=>void send()}><Icon name="refresh"/>Retry</button>{error&&<span role="alert">{error}</span>}</span>;
}
function Turn({runId,parts,store,actions,apply,actionPending,running,onChangeReading,onAnnounce,onComplete}:{runId:string;parts:ShellPart[];store:BoardStore;actions:DockActions;apply?:ApplyAskPatch;actionPending:boolean;running:boolean;onChangeReading:(text:string)=>void;onAnnounce:(text:string)=>void;onComplete:(text:string)=>void}) {
 const [showChecked,setShowChecked]=React.useState(0);
 const answer=parts.find(p=>p.type==='data-answer')?.data,question=parts.find(p=>p.type==='data-question');
 const widgets=parts.filter(p=>p.type==='data-widget').map(p=>p.data).filter(w=>answer?.widgetRefs.some(ref=>ref.widgetId===w.widgetId&&ref.version===w.version));
 const sources=groupSources(parts.filter(p=>p.type==='data-source').map(p=>p.data),answer,widgets);
 const display=actions.displayFor?.(runId),bindings=answerBindings(widgets,display,actions.answerBindings);
 const reading={interpretation:interpretation(parts),reportId:store.getState().reportId,onApplyAskPatch:apply,actionPending,onChangeReading};
 const onEvidence=actions.onEvidence?(id:string)=>actions.onEvidence!(id,runId):undefined;
 const onBoundValue=actions.onBoundValue?(s:Segment)=>actions.onBoundValue!(s,runId):undefined;
 const terminal=parts.find(p=>p.type==='data-run'),status=terminal?.data.status??(answer?.limitation?answer.status:undefined);
 const approvalRevision=useStore(store,s=>s.approvalRevision);
 const details=useRunDetails(runId,!!terminal,approvalRevision,actions.readRunDetails),decision=approvalMessage(details?.approval);
 const errors=parts.filter(p=>p.type==='data-error');
 const coverageEnding=isCoverageEnding(terminal?.data.finishReason,answer?.limitation);
 const retryable=!coverageEnding&&(canRetryEnding(terminal?.data.finishReason??answer?.limitation?.code)||errors.some(p=>p.data.retryable));
 const count=answer?.coverage.flatMap(c=>c.gap?.cells??[]).length??0;
 const suppressed=answer?.coverage.every(c=>!c.gap||c.gap.missingReason==='suppressed');
 const reasons:Record<string,string>={budget_reached:'The answer stopped at its spending limit.',no_progress:'The answer stopped because it was not making progress.',pending_fetch:'Part of the answer waits for a source to be fetched.',awaiting_choice:'Choose an option below.'};
 const cause=answer?.limitation?.message??(terminal?terminalMessages[terminal.data.finishReason?.split(':',1)[0]??'']:undefined);
 const partial=cause??(answer?.reason?reasons[answer.reason]:count?`${count} values ${suppressed?'suppressed by the publisher':'missing'}.`:answer?.coverage.find(c=>c.state!=='covered')?.detail.split('\n\n')[0]??'The requested step did not finish. Retry or narrow the question.');
 const refusalShown=question||answer?.answerType==='clarification'||answer?.limitations.length||answer?.coverage.length||answer?.claims.length;
 const statusText=decision|| (coverageEnding?(!answer?cause??'':''):status==='partial'?`Partial: ${partial}`:status==='failed'?`Failed: ${cause??errors.at(-1)?.data.message??'The requested step could not finish. Retry or narrow the question.'}`:status==='cancelled'?`Stopped: ${cause??'The run was cancelled. Ask again to continue.'}`:status==='needs_input'?'Waiting: choose an option or answer in your own words.':status==='awaiting_approval'?'Waiting: this step needs approval.':status==='refused'&&!refusalShown&&cause?`Unable to answer: ${cause}`:'');
 const sentences=answer?summaryFromNotes(answer,widgets,bindings):[];
 // Display is server-validated. Copy the same short non-statistical summary as shown.
 const copy=sentences.length?summaryText(sentences,bindings,sources):answer?claimsText({...answer,claims:widgets.length?answer.claims.filter(c=>!c.valueRefs.length):answer.claims},bindings,sources,display):'';
 const lived=React.useRef(running&&!answer),announced=React.useRef('');
 React.useEffect(()=>{if(running&&!answer)lived.current=true;if(lived.current&&(answer||terminal||question)){
  // Intl segments decimals and abbreviations without cutting an exact value in half.
  const first=[...new Intl.Segmenter('en',{granularity:'sentence'}).segment(copy.split('\n\n')[0])][0]?.segment.trim()??'';
  const message=question&&!coverageEnding?`Waiting: ${question.data.text}`:answer?`Answer ready.${first?` ${first}`:''}`:statusText;
  // The question can arrive before its coverage answer and terminal cause.
  if((!announced.current||coverageEnding)&&announced.current!==message){announced.current=message;onComplete(message);}
 }},[running,answer,terminal,question,copy,statusText,coverageEnding,onComplete]);
 const title=(id:string)=>widgets.find(w=>w.widgetId===id)?.spec?.title??store.getState().widgets[id]?.current.spec?.title;
 function openWidget(id:string){const tile=document.getElementById(`widget-${id}`);tile?.scrollIntoView({block:'nearest',behavior:'auto'});tile?.classList.remove('tile-highlight');requestAnimationFrame(()=>tile?.classList.add('tile-highlight'));}
 const questionContent=question?<Question question={question.data} store={store} onAnswer={actions.onAnswer} onApplyAskPatch={apply} actionPending={actionPending}/>:undefined;
 return <>
   <Work approvalOutcome={decision} guards={details?.guards} parts={parts} answer={answer} running={running} widgets={widgets} bindings={bindings} display={display} sources={sources} onEvidence={onEvidence} onBoundValue={onBoundValue} showChecked={showChecked} {...reading}/>
   <NotApplied interpretation={reading.interpretation}/>
   {answer?<Answer answer={answer} questionContent={questionContent} coverageEnding={coverageEnding} bindings={bindings} {...actions} {...reading} display={display} sources={sources} widgets={widgets} inTurn onEvidence={onEvidence} onBoundValue={onBoundValue} onWidget={openWidget} widgetTitle={title}
       renderFetch={actions.onFetch&&actions.onFetchStatus?(offerId,label)=><FetchControl offerId={offerId} label={label} disabled={actionPending} read={(_,s)=>actions.onFetchStatus!({reportId:reading.reportId,offerId},s)} request={(_,s)=>actions.onFetch!({reportId:reading.reportId,runId,offerId},s)} onAskAgain={apply?async a=>{await apply({reportId:reading.reportId,action:clientAction(a)});}:undefined}/>:undefined}/>:questionContent}
   {parts.filter(p=>p.type==='data-coverage').filter(()=>!answer?.coverage.length).map(p=>!!p.data.gaps.length&&<div className="status-note" key={p.id}>{p.data.gaps.map((g,i)=><p key={i}>{g.subject}: {g.needed}</p>)}</div>)}
   {!!statusText&&<div className="run-status" data-status={decision?'resolved':status}><Icon name={decision?'check':status==='cancelled'?'stop':['needs_input','awaiting_approval'].includes(status??'')?'pause':'alert'}/><span>{statusText}</span>{['failed','partial','cancelled'].includes(status??'')&&retryable&&actions.onRetry&&<RetryRun disabled={actionPending} retry={()=>actions.onRetry!(runId,reading.reportId)}/>}<StatisticsSuggestions {...reading}/></div>}
   {details&&<RunReceipt calls={details.calls}/>}
   {!terminal&&errors.map(p=><p key={p.id} role="alert">{p.data.message}</p>)}
   {!!errors.length&&<details><summary>Technical details</summary>{errors.map(p=><p key={p.id}>Reference for support: {p.data.traceRef}</p>)}</details>}
   {!statusText&&<StatisticsSuggestions {...reading}/>}
   {(answer||terminal)&&<AnswerActions text={copy} onChecked={()=>setShowChecked(n=>n+1)} onAnnounce={onAnnounce}>{actions.onFeedback&&<Feedback store={store} run={runId} initial={actions.feedbackFor?.(runId)} send={actions.onFeedback} onAnnounce={onAnnounce}/>}</AnswerActions>}
 </>;
}
export function Dock({store,onClose,...actions}:{store:BoardStore;onClose?:()=>void}&DockActions) {
 const lock=React.useRef(false),[actionPending,setActionPending]=React.useState(false);
 const [prefill,setPrefill]=React.useState<{text:string}>();
 const {message:announcement,say:announce,finish}=useAnnouncements();
 const apply:ApplyAskPatch|undefined=actions.onApplyAskPatch?async req=>{if(lock.current)throw new Error('An action is already in progress. Please wait.');lock.current=true;setActionPending(true);try{await actions.onApplyAskPatch!(req);}finally{lock.current=false;setActionPending(false);}}:undefined;
 const parts=useStore(store,s=>s.parts),messages=useStore(store,s=>s.userMessages),active=useStore(store,s=>s.activeRuns),live=useStore(store,s=>s.liveRuns);
 const completed=new Set(Object.values(parts).filter(p=>p.type==='data-answer'||p.type==='data-run'||p.type==='data-question').map(p=>p.runId));
 const step=Object.values(parts).filter(p=>p.type==='data-progress').filter(p=>active[p.runId]&&!completed.has(p.runId)).at(-1);
 React.useEffect(()=>{if(step)announce(step.data.label);},[step,announce]);
 React.useEffect(()=>{if(actionPending)announce('Applying…');},[actionPending,announce]);
 const runs=[...new Set([...Object.values(messages).map(m=>m.runId),...Object.values(parts).map(p=>p.runId)])];
 return <aside className="conversation-dock" aria-label="Conversation"><header className="dock-header"><h2>Conversation</h2><span className="badge">Evidence led</span>{onClose&&<button className="dock-close" aria-label="Close conversation" onClick={onClose}><Icon name="close"/></button>}</header>
   <div className="conversation-history" role="log" aria-live="off" aria-label="Conversation messages">{!runs.length&&<p className="dock-empty">Ask “What can I research?” to see loaded measures, countries, periods and example questions.</p>}
   {runs.map(runId=><section key={runId} id={`turn-${runId}`} className="conversation-turn" data-live={live[runId]||undefined} aria-label="Conversation turn">{Object.values(messages).filter(m=>m.runId===runId).map(m=><div key={m.id} className="user-message"><small>You</small><p>{m.text}</p></div>)}<Turn runId={runId} parts={Object.values(parts).filter(p=>p.runId===runId)} store={store} actions={actions} apply={apply} actionPending={actionPending} running={!!active[runId]} onChangeReading={text=>setPrefill({text})} onAnnounce={announce} onComplete={finish}/></section>)}</div>
   <div className="sr-only" role="status" aria-live="polite" aria-atomic="true">{announcement}</div>
   <Composer store={store} onSend={actions.onSend} onStop={actions.onStop} prefill={prefill}/>
 </aside>;
}
