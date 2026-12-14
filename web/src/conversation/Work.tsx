'use client';
import React,{useEffect,useId,useRef,useState} from 'react';
import type {AnswerBindings,AnswerPart,ShellPart,WidgetPart} from '../board/types';
import type {Display,Segment} from '../stream/types';
import {Interpretation,type InterpretationProps} from './Interpretation';
import {checkedValues,gapTitle,type SourceGroup} from './answer-model';
import {CitationChips,ValueChip} from './Chips';
import {Claims} from './Claims';
import {Icon} from '../design/Icon';
import {WorkingLine,type WorkingStep} from '../design/WorkingLine';
import type {GuardReceipt} from './RunReceipt';
import {isCoverageEnding} from './terminal';

// Presentation of structured stages only. Failed progress labels can contain
// the entire error; its cause belongs to the turn's single status line.
const stages:Record<string,string>={planning:'planning',analysis:'analysis',evidence:'checking evidence',
 reading:'reading',lookup:'looking up sources',calculation:'calculating',render:'preparing the result'};

export type WorkProps=Partial<InterpretationProps>&{approvalOutcome?:string;guards?:GuardReceipt[];parts:ShellPart[];answer?:AnswerPart;running:boolean;widgets:WidgetPart[];bindings:AnswerBindings;display?:Display;sources:SourceGroup[];onEvidence?:(id:string)=>void;onBoundValue?:(s:Segment)=>void;showChecked?:number};
export function Work({approvalOutcome,guards=[],parts,answer,running,widgets,bindings,display,sources,onEvidence,onBoundValue,showChecked=0,...reading}:WorkProps) {
 const id=useId(),[open,setOpen]=useState(running&&!answer),[tableOpen,setTableOpen]=useState(false);
 const sawRunning=useRef(running&&!answer),personOpened=useRef(false);
 const terminal=parts.find(p=>p.type==='data-run');
 const failed=terminal?.data.status==='failed';
 const cancelled=terminal?.data.status==='cancelled';
 const timedOut=terminal?.data.finishReason?.split(':',1)[0]==='TIMEOUT';
 const coverageEnding=isCoverageEnding(terminal?.data.finishReason,answer?.limitation);
 const waiting=!approvalOutcome&&!coverageEnding&&(answer?.answerType==='clarification'||parts.some(p=>p.type==='data-question')||terminal?.type==='data-run'&&['needs_input','awaiting_approval'].includes(terminal.data.status));
 const heldCoverage=answer?.answerType==='coverage'&&(answer.question||parts.some(p=>p.type==='data-question'))?answer.coverage.filter(c=>c.state==='covered'):[];
 const steps=parts.filter(p=>p.type==='data-progress');
 const stopped=failed||cancelled||timedOut||steps.some(p=>p.data.status==='failed');
 const current=steps.find(p=>p.data.status==='failed')??[...steps].reverse().find(p=>p.data.status==='running')??steps.at(-1);
 const timeline=steps.map(p=>{
   const interrupted=p.data.status==='failed'||!!terminal&&p.data.status==='running';
   const status=interrupted?(timedOut?'timed_out':cancelled?'stopped':failed||p.data.status==='failed'?'failed':coverageEnding?'done':'stopped'):p.data.status;
   return {id:p.id,label:interrupted?(stages[p.data.stage]??'the requested step'):p.data.label,status};
 });
 const values=answer?checkedValues(answer,widgets):[];
 useEffect(()=>{if(running&&!answer){sawRunning.current=true;setOpen(true);}},[running,answer]);
 useEffect(()=>{if(!answer||stopped||!sawRunning.current||personOpened.current)return;const timer=setTimeout(()=>{if(!personOpened.current)setOpen(false);},600);return()=>clearTimeout(timer);},[answer,stopped]);
 useEffect(()=>{if(stopped&&sawRunning.current)setOpen(true);},[stopped]);
 useEffect(()=>{if(showChecked){personOpened.current=true;setOpen(true);setTableOpen(true);}},[showChecked]);
 const publishers=[...new Set(sources.map(s=>s.publisher))].join(', ');
 const elapsed=terminal?.type==='data-run'?terminal.data.latencyMs:current?.data.elapsedMs;
 const details=guards.length||steps.length||values.length||sources.length||heldCoverage.length||reading.interpretation?.understood||reading.interpretation?.corrections?.items.length||reading.interpretation?.assumptions?.items.length
   ||answer?.coverage.some(c=>c.gap||c.detail.includes('\n\nSearch details:\n'))||answer&&answer.claims.length>3;
 if((answer||terminal)&&!details)return null;
 const checked=values.length?`Checked ${values.length} values${publishers?` from ${publishers}`:''}`:'';
 const summary=[checked,steps.length?`${steps.length} ${steps.length===1?'step':'steps'}`:'',elapsed&&elapsed>=5000?`${Math.round(elapsed/1000)} s`:''].filter(Boolean).join(' · ');
 const label=stopped?`Stopped at: ${stages[current?.data.stage??'']??'the requested step'}`:approvalOutcome?'Work details':waiting?'Waiting for your choice':answer?summary||'Work details':current?.data.label??(running?'Working on your question…':'Work details');
 return <section className="work" aria-label="Work details">
   <button className="work-trigger" type="button" aria-expanded={open} aria-controls={id} onClick={()=>{if(!open)personOpened.current=true;setOpen(!open);}}>
     <Icon name="chevron" className="work-chevron"/><Icon name={stopped?(cancelled?'stop':'alert'):waiting?'pause':values.length?'check':'source'}/>
     {((running&&!answer)||stopped)&&steps.length
       ?<WorkingLine steps={timeline.map(p=>({...p,status:p.status==='skipped'?'pending':p.status as WorkingStep['status']}))}/>
       :<span>{label}</span>}{running&&elapsed&&elapsed>=5000?<small>{Math.round(elapsed/1000)} s</small>:null}
   </button>
   <div id={id} className="work-body" hidden={!open} aria-live="off" onClick={()=>{personOpened.current=true;}}><ol className="work-timeline">
     <Interpretation {...reading} reportId={reading.reportId??''} timeline/>
     {!!heldCoverage.length&&<li className="work-data"><Icon name="source"/><div><details><summary>Held coverage</summary><ul aria-label="Held coverage">{heldCoverage.map((item,i)=><li key={i}><strong>{item.scope}</strong><p>{item.detail}</p></li>)}</ul></details></div></li>}
     {!!guards.length&&<li className="work-data"><details><summary>Evidence guards</summary><ul>{guards.map(g=><li key={`${g.name}:${g.outcome}`}>{g.name} · {g.outcome}</li>)}</ul></details></li>}
     {timeline.map(p=><li key={p.id} data-step-status={p.status}><span className="work-step-icon" role="img" aria-label={{done:'Completed',running:'Running',failed:'Failed',stopped:'Stopped',timed_out:'Timed out',skipped:'Skipped'}[p.status]}><Icon name={p.status==='done'?'check':p.status==='failed'||p.status==='timed_out'?'alert':p.status==='stopped'?'stop':p.status==='skipped'?'pause':'source'}/></span><span>{p.label}</span></li>)}
     {!!values.length&&<li className="work-data"><Icon name="source"/><div><span>Checked {values.length} values</span>
       <details open={tableOpen} onToggle={e=>setTableOpen(e.currentTarget.open)}><summary>Checked values ({values.length})</summary><div className="checked-values-scroll">
         <table className="checked-values"><caption className="sr-only">Every checked value and its source</caption><thead><tr><th>Series</th><th>Period</th><th>Value</th><th>Source</th></tr></thead><tbody>{values.map(v=>{const cell=bindings.value(v.ref);return <tr key={v.key}><th scope="row">{v.series||'Stored result'}</th><td>{v.period||'—'}</td><td>{cell?<ValueChip value={v} cell={cell} sources={sources} onEvidence={onEvidence} onBoundValue={onBoundValue}/>:<span className="notice">Value unavailable</span>}</td><td><CitationChips ids={v.evidenceIds} sources={sources} onEvidence={onEvidence}/></td></tr>;})}</tbody></table>
       </div></details>
     </div></li>}
     {answer?.coverage.map((item,i)=>(item.gap||item.detail.includes('\n\nSearch details:\n'))&&<li key={`coverage-${i}`} className="work-data"><Icon name="source"/><div>{item.gap&&<details><summary>{gapTitle(item)}</summary><p>{item.gap.metricLabel} · {item.gap.publisher}</p><table><thead><tr><th>Period</th><th>Reason</th></tr></thead><tbody>{item.gap.cells.map((c,n)=><tr key={n}><td>{c.period}</td><td title={c.missingReason??undefined}>{c.missingDetail??'Reason unavailable'}</td></tr>)}</tbody></table></details>}{item.detail.includes('\n\nSearch details:\n')&&<details><summary>Search details</summary><p>{item.detail.split('\n\nSearch details:\n').slice(1).join('\n\n')}</p></details>}</div></li>)}
     {sources.map(s=><li key={s.number}><Icon name="source"/><button className="chip source-chip" onClick={()=>onEvidence?.(s.evidenceIds[0])} disabled={!onEvidence}>{s.publisher} · {s.title} · {s.evidenceIds.length} values</button></li>)}
     {widgets.flatMap(w=>w.renderTables.annotations).filter(a=>a.values._vw_kind==='summary'&&a.values._vw_first_period).map((a,i)=><li key={`calc-${i}`}><Icon name="check"/>{a.values._vw_measure_label
       ?<span>{`Checked ${a.values._vw_measure_label} ${a.values._vw_period_text}`}</span>
       :<span>Checked change {String(a.values._vw_first_period)}–{String(a.values._vw_last_period)}<small>{a.values._vw_change_unavailable?String(a.values._vw_change_unavailable):'Last value minus first value; change divided by first value for the percentage.'}</small></span>}</li>)}
     {answer&&<li className="work-claims"><Claims claims={widgets.length?answer.claims.filter(c=>!c.valueRefs.length):answer.claims.slice(3)} bindings={bindings} display={display} sources={sources} onEvidence={onEvidence} onBoundValue={onBoundValue}/></li>}
   </ol></div>
 </section>;
}
