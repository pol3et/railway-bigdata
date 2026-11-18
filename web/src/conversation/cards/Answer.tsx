'use client';
import React from 'react';
import type {Display,Segment} from '../../stream/types';
import type {AnswerBindings,AnswerPart,WidgetPart} from '../../board/types';
import {WebSearch,type WebSearchActions} from './WebSearch';
import {StatisticsSuggestions,type InterpretationProps} from '../Interpretation';
import {Summary} from '../Summary';
import {Gaps} from '../Gaps';
import {Claims} from '../Claims';
import {answerBindings,groupSources,summaryFromNotes,type SourceGroup} from '../answer-model';
import {Icon} from '../../design/Icon';

const verdictLabels:Record<string,string>={met:'Met',not_met:'Not met',partly_met:'Partly met',too_early:'Too early',insufficient_evidence:'Insufficient evidence',not_covered:'Not held'};
export function summaryVerdict(verdicts:AnswerPart['verdicts']) {if(verdicts.some(v=>v.label==='not_met'))return 'Not met';return verdicts.length&&verdicts.every(v=>v.label==='met')?'Met':'Open';}
export type AnswerProps=WebSearchActions&Partial<InterpretationProps>&{answer:AnswerPart;bindings?:AnswerBindings;display?:Display;onBoundValue?:(s:Segment)=>void;onEvidence?:(id:string)=>void;onWidget?:(id:string)=>void;renderFetch?:(id:string,label:string)=>React.ReactNode;widgetTitle?:(id:string)=>string|undefined;widgets?:WidgetPart[];sources?:SourceGroup[];inTurn?:boolean};
export function Answer({answer,bindings:provided,display,onEvidence,onBoundValue,onWidget,renderFetch,widgetTitle,widgets=[],sources:providedSources,inTurn=false,reportId='',...reading}:AnswerProps) {
 const sources=providedSources??groupSources([],answer,widgets),bindings=answerBindings(widgets,display,provided);
 const sentences=summaryFromNotes(answer,widgets,bindings);
 const coverage=answer.coverage.filter(c=>answer.answerType==='coverage'||answer.claims.some(c=>c.id.startsWith('e2-'))||c.state!=='covered');
 return <article className="answer-card" aria-label="Assistant answer">
   {!!answer.verdicts.length&&<div className="verdicts" aria-label="Verdicts"><span className="summary-chip" data-verdict={summaryVerdict(answer.verdicts)}>{summaryVerdict(answer.verdicts)}</span>{answer.verdicts.map(v=><span key={v.aspect} data-aspect={v.aspect} className={`verdict verdict-${v.label}`}><strong>{v.aspect}</strong>{verdictLabels[v.label]}{v.basis==='excerpts'&&<small>excerpt-based</small>}{(v.provisionalLabel||v.blockedByLinks.length>0)&&<small>provisional</small>}{v.note&&<small>{v.note}</small>}</span>)}</div>}
   {answer.limitation&&<div className="status-note" data-tone="warning" role={inTurn?undefined:'status'}><Icon name="alert"/><strong>Statistics could not run</strong><p>{answer.limitation.message}</p></div>}
   {answer.status==='refused'&&!answer.limitation&&<p>Request refused. See the available coverage and alternatives below.</p>}
   {sentences.length?<Summary sentences={sentences} bindings={bindings} sources={sources} onEvidence={onEvidence} onBoundValue={onBoundValue}/>:
     <div className="answer-summary"><Claims claims={widgets.length?answer.claims.filter(c=>!c.valueRefs.length).slice(0,3):answer.claims.slice(0,3)} bindings={bindings} display={display} sources={sources} onEvidence={onEvidence} onBoundValue={onBoundValue} focus={reading.interpretation?.understood?.focusClaimIds}/></div>}
   {!!coverage.length&&<Gaps coverage={coverage} showDetails={!inTurn} renderFetch={renderFetch}/>}
   {!!answer.limitations.length&&<ul className="limitations" aria-label="Limitations">{answer.limitations.map((s,i)=><li key={i}>{s}</li>)}</ul>}
   <StatisticsSuggestions {...reading} reportId={reportId}/>
   {!!answer.widgetRefs.length&&<div className="widget-links">{answer.widgetRefs.map(ref=><button key={ref.widgetId} className="chip widget-link-chip" disabled={!onWidget} onClick={()=>onWidget?.(ref.widgetId)} aria-label={`Show ${widgetTitle?.(ref.widgetId)??'result'} on the board, version ${ref.version}`}><Icon name="locate"/>On the board: {widgetTitle?.(ref.widgetId)??'Result'}</button>)}</div>}
   {answer.nextActions.filter(a=>a.kind==='fetch_source'&&!coverage.some(c=>c.fetchCandidates.includes(a.ref))).slice(0,3).map(a=><React.Fragment key={a.ref}>{renderFetch?renderFetch(a.ref,a.label):<button disabled>{a.label}</button>}</React.Fragment>)}
   {reportId&&answer.nextActions.filter(a=>a.kind==='search_web').map(a=><WebSearch key={a.ref} reportId={reportId} offerId={a.ref} {...reading}/>)}
 </article>;
}
