'use client';
import React,{useContext} from 'react';
import type {Display,Segment} from '../../stream/types';
import type {AnswerBindings,AnswerPart,WidgetPart} from '../../board/types';
import {WebSearchOffer,type WebSearchActions} from './WebSearch';
import {StatisticsSuggestions,type InterpretationProps} from '../Interpretation';
import {Summary} from '../Summary';
import {Gaps} from '../Gaps';
import {Claims} from '../Claims';
import {answerBindings,clarificationText,groupSources,summaryFromNotes,type SourceGroup} from '../answer-model';
import {Icon} from '../../design/Icon';
import {BoardHistoryContext,useWidgetLink} from '../../board/WidgetLink';
import type {BoardStore} from '../../board/store';

type BoardLinkProps={widgetId:string;version:number;title?:string;onWidget?:(id:string)=>void};
function PlainBoardLink({widgetId,version,title,onWidget}:BoardLinkProps){
 return <button className="chip widget-link-chip" disabled={!onWidget} onClick={()=>onWidget?.(widgetId)} aria-label={`On the board: ${title??'Result'}, version ${version}. Show result`}><Icon name="locate"/>On the board: {title??'Result'}</button>;
}
function HistoryBoardLink(props:BoardLinkProps&{store:BoardStore}){
 const link=useWidgetLink(props.widgetId,props.store);
 if(!link.removed)return <PlainBoardLink {...props}/>;
 return <button className="chip widget-link-chip" disabled={link.disabled} onClick={()=>void link.restore()}><Icon name="locate"/>Removed from the board · Restore</button>;
}
/** Inside a report the chip follows board history; standalone renders keep the plain link. */
function BoardLink(props:BoardLinkProps){const store=useContext(BoardHistoryContext);return store?<HistoryBoardLink {...props} store={store}/>:<PlainBoardLink {...props}/>;}

const verdictLabels:Record<string,string>={met:'Met',not_met:'Not met',partly_met:'Partly met',too_early:'Too early',insufficient_evidence:'Insufficient evidence',not_covered:'Not held'};
export function summaryVerdict(verdicts:AnswerPart['verdicts']) {if(verdicts.some(v=>v.label==='not_met'))return 'Not met';return verdicts.length&&verdicts.every(v=>v.label==='met')?'Met':'Open';}
export type AnswerProps=WebSearchActions&Partial<InterpretationProps>&{answer:AnswerPart;questionContent?:React.ReactNode;coverageEnding?:boolean;bindings?:AnswerBindings;display?:Display;onBoundValue?:(s:Segment)=>void;onEvidence?:(id:string)=>void;onWidget?:(id:string)=>void;renderFetch?:(id:string,label:string)=>React.ReactNode;widgetTitle?:(id:string)=>string|undefined;widgets?:WidgetPart[];sources?:SourceGroup[];inTurn?:boolean};
export function Answer({answer,questionContent,coverageEnding=false,bindings:provided,display,onEvidence,onBoundValue,onWidget,renderFetch,widgetTitle,widgets=[],sources:providedSources,inTurn=false,reportId='',...reading}:AnswerProps) {
 const sources=providedSources??groupSources([],answer,widgets),bindings=answerBindings(widgets,display,provided);
 const sentences=answer.summary?[]:summaryFromNotes(answer,widgets,bindings);
 const question=answer.question?.text??(answer.answerType==='clarification'?clarificationText(answer):undefined);
 const coverageChoices=!!(questionContent||question)&&answer.answerType==='coverage';
 const statements=(coverageChoices||coverageEnding)?answer.coverage.filter(c=>c.state==='not_covered').map(c=>c.detail):[];
 if(coverageEnding&&answer.limitation)statements.push(answer.limitation.message);
 const leading=[...new Set(statements)];
 const limitations=[...new Set([...answer.limitations,...(question&&answer.limitation?[answer.limitation.message]:[])])].filter(text=>text!==question&&!leading.includes(text));
 const coverage=answer.coverage.filter(c=>!leading.includes(c.detail)&&(!coverageChoices||c.state!=='covered')&&(answer.answerType==='coverage'||answer.claims.some(c=>c.id.startsWith('e2-'))||c.state!=='covered'));
 return <article className="answer-card" aria-label="Assistant answer">
   {!!leading.length&&<div className="coverage-statement answer-summary">{leading.map(text=><p key={text}>{text}</p>)}</div>}
   {!!answer.verdicts.length&&<div className="verdicts" aria-label="Verdicts"><span className="summary-chip" data-verdict={summaryVerdict(answer.verdicts)}>{summaryVerdict(answer.verdicts)}</span>{answer.verdicts.map(v=><span key={v.aspect} data-aspect={v.aspect} className={`verdict verdict-${v.label}`}><strong>{v.aspect}</strong>{verdictLabels[v.label]}{v.basis==='excerpts'&&<small>excerpt-based</small>}{(v.provisionalLabel||v.blockedByLinks.length>0)&&<small>provisional</small>}{v.note&&<small>{v.note}</small>}</span>)}</div>}
   {answer.limitation&&!coverageEnding&&!inTurn&&!question&&<div className="status-note" data-tone="warning" role="status"><Icon name="alert"/><strong>{['model_not_qualified','service_unavailable','no_accepted_statistics'].includes(answer.limitation.reason)?'Statistics could not run':'Analysis stopped'}</strong><p>{answer.limitation.message}</p></div>}
   {answer.summary||sentences.length?<Summary summary={answer.summary} sentences={sentences} bindings={bindings} sources={sources} onEvidence={onEvidence} onBoundValue={onBoundValue}/>:
     !!answer.claims.length&&<div className="answer-summary"><Claims claims={widgets.length?answer.claims.filter(c=>!c.valueRefs.length).slice(0,3):answer.claims.slice(0,3)} bindings={bindings} display={display} sources={sources} onEvidence={onEvidence} onBoundValue={onBoundValue} focus={reading.interpretation?.understood?.focusClaimIds}/></div>}
   {(!!coverage.length||answer.linkedView)&&<Gaps coverage={coverage} gapOffers={answer.gapOffers} linkedView={answer.linkedView} reportId={reportId} {...reading} showDetails={!inTurn} renderFetch={renderFetch}/>}
   {questionContent}
   {question&&!questionContent&&<div className="question-card" aria-label="Assistant question"><strong>{question}</strong>
     {!!answer.question?.options.length&&<ul className="question-options">{answer.question.options.map(option=><li key={option.id}><strong>{option.label}</strong><p>{option.consequence}</p></li>)}</ul>}
     <button type="button" className="chip" onClick={()=>document.getElementById('followup')?.focus()}>Answer in my own words</button>
   </div>}
   {!inTurn&&<StatisticsSuggestions {...reading} reportId={reportId}/>}
   {!!answer.widgetRefs.length&&<div className="widget-links">{answer.widgetRefs.map(ref=><BoardLink key={ref.widgetId} widgetId={ref.widgetId} version={ref.version} title={widgetTitle?.(ref.widgetId)} onWidget={onWidget}/>)}</div>}
   {answer.nextActions.filter(a=>a.kind==='fetch_source'&&!coverage.some(c=>c.fetchCandidates.includes(a.ref))).slice(0,3).map(a=><React.Fragment key={a.ref}>{renderFetch?renderFetch(a.ref,a.label):<button disabled>{a.label}</button>}</React.Fragment>)}
   {reportId&&answer.nextActions.filter(a=>a.kind==='search_web'&&!answer.gapOffers?.items.some(o=>o.webOfferId===a.ref)).map(a=><WebSearchOffer key={a.ref} reportId={reportId} offerId={a.ref} label={a.label} disabled={reading.actionPending} {...reading}/>)}
   {!!limitations.length&&<ul className="limitations" aria-label="Limitations">{limitations.map((s,i)=><li key={i}>{s}</li>)}</ul>}
 </article>;
}
