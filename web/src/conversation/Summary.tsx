'use client';
import React from 'react';
import type {AnswerBindings} from '../board/types';
import type {Segment} from '../stream/types';
import type {SourceGroup,SummarySegment} from './answer-model';
import {CitationChips,ValueChip} from './Chips';

/** Presentation seam for validated segments; this is deliberately not a wire contract. */
export function Summary({sentences,bindings,sources,onEvidence,onBoundValue}:{sentences:SummarySegment[][];bindings:AnswerBindings;sources:SourceGroup[];onEvidence?:(id:string)=>void;onBoundValue?:(segment:Segment)=>void}) {
 return <div className="answer-summary">{sentences.slice(0,3).map((sentence,i)=><p key={i}>{sentence.map((s,j)=>{
   if(s.kind==='text')return <React.Fragment key={j}>{s.text}</React.Fragment>;
   if(s.kind==='citation')return <CitationChips key={j} ids={s.evidenceIds} sources={sources} onEvidence={onEvidence}/>;
   const cell=bindings.value(s.ref);
   return cell?<ValueChip key={j} value={{...s,key:String(j)}} cell={cell} sources={sources} onEvidence={onEvidence} onBoundValue={onBoundValue}/>:<span className="notice" key={j}>Value unavailable</span>;
 })}</p>)}</div>;
}
