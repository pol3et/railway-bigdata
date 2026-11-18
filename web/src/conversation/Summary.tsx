'use client';
import React from 'react';
import type {AnswerBindings} from '../board/types';
import type {Segment} from '../stream/types';
import type {StatisticsSummary} from '../generated/contracts';
import {resolvedSummary,sourceFor,type SourceGroup,type SummarySegment} from './answer-model';
import {CitationChips,ValueChip} from './Chips';
import {HoverCard} from '../design/HoverCard';

/** Presentation seam for validated segments; this is deliberately not a wire contract. */
export function Summary({summary,sentences,bindings,sources,onEvidence,onBoundValue}:{summary?:StatisticsSummary;sentences:SummarySegment[][];bindings:AnswerBindings;sources:SourceGroup[];onEvidence?:(id:string)=>void;onBoundValue?:(segment:Segment)=>void}) {
 const content=summary?resolvedSummary(summary):sentences;
 return <div className="answer-summary">{content.slice(0,3).map((sentence,i)=><p key={i}>{sentence.map((s,j)=>{
   if(s.kind==='text')return <React.Fragment key={j}>{s.text}</React.Fragment>;
   if(s.kind==='citation')return <CitationChips key={j} ids={s.evidenceIds} sources={sources} onEvidence={onEvidence}/>;
   if(s.kind==='resolved_value'){
     const source=sourceFor(s.evidenceIds[0],sources),cell=bindings.value(s.ref);
     const label=`${s.text} ${s.unit}, ${s.series} ${s.period}.${s.qualification} ${source?.publisher??'Stored source'}. Open source`;
     const open=()=>onBoundValue?onBoundValue({kind:'value',text:s.text,ref:{handle:s.ref.handle,row_id:s.ref.rowId,column:s.ref.column},cell,evidence_ids:s.evidenceIds}):onEvidence?.(s.evidenceIds[0]);
     // Same chip/hover pattern as legacy values; the host has already formatted
     // this text and supplies the unit as its own ordered sentence segment.
     return <HoverCard key={j} content={<><strong>{s.text} {s.unit}</strong><p>{s.series} · {s.period}</p><small>{source?.publisher??'Stored source'}{s.qualification}</small><button type="button" disabled={!onBoundValue&&!onEvidence} onClick={open}>Show source</button></>}>
       <button type="button" className="value-chip" data-value-ref={s.ref.ref} aria-label={label} disabled={!onBoundValue&&!onEvidence} onClick={open}>{s.text}</button>
     </HoverCard>;
   }
   const cell=bindings.value(s.ref);
   return cell?<ValueChip key={j} value={{...s,key:String(j)}} cell={cell} sources={sources} onEvidence={onEvidence} onBoundValue={onBoundValue}/>:<span className="notice" key={j}>Value unavailable</span>;
 })}</p>)}</div>;
}
