import React from 'react';
import type {AnswerBindings,AnswerPart} from '../board/types';
import type {Display,Segment} from '../stream/types';
import {groupDigits,placeLabel,unitTitle} from '../widgets/format';
import {HoverCard} from '../design/HoverCard';
import {CitationChips,ValueChip} from './Chips';
import type {SourceGroup} from './answer-model';

export function Claims({claims,bindings,display,sources,onEvidence,onBoundValue,focus=[]}:{claims:AnswerPart['claims'];bindings?:AnswerBindings;display?:Display;sources:SourceGroup[];onEvidence?:(id:string)=>void;onBoundValue?:(segment:Segment)=>void;focus?:string[]}) {
 const segmentView=(s:Segment,i:number)=>s.kind==='text'?<React.Fragment key={i}>{placeLabel(s.text)}</React.Fragment>:
   <HoverCard key={i} content={<><p>{s.kind==='quote'?s.text:groupDigits(placeLabel(s.text))}</p><small>{s.cell?`Exact value: ${s.cell.value} ${unitTitle(s.unit_code??s.cell.unit_label)}`:'Stored source'}</small></>}>
     <button className="value-chip" aria-label={`${s.kind==='quote'?s.text:groupDigits(placeLabel(s.text))}. ${s.cell?`Exact value: ${s.cell.value} ${unitTitle(s.unit_code??s.cell.unit_label)}`:'Stored source'}. Open source`} title={s.cell?`Exact value: ${s.cell.value} ${unitTitle(s.unit_code??s.cell.unit_label)}`.trim():s.kind==='value'?`Exact value: ${s.text}`:undefined}
       onClick={()=>onBoundValue?onBoundValue(s):onEvidence?.(s.evidence_ids?.[0]??'')}>{s.kind==='quote'?s.text:groupDigits(placeLabel(s.text))}</button>
   </HoverCard>;
 return <>{claims.map(claim=>{
   const resolved=display?.claims.find(c=>c.claim_id===claim.id);
   if(resolved)return <div className="claim-row" key={claim.id}><p>{focus.includes(claim.id)?<strong>{resolved.segments.map(segmentView)}</strong>:resolved.segments.map(segmentView)}</p></div>;
   const pieces=claim.text.split(/(\{[vq][A-Za-z0-9_-]+\})/g);
   // Keep the existing fail-closed guard: model prose with unbound numbers is hidden.
   if(pieces.some(p=>!/^\{[vq][A-Za-z0-9_-]+\}$/.test(p)&&/\p{N}/u.test(p)))return <p className="claim-hidden" key={claim.id}>Claim unavailable: one of its numbers is not linked to a stored value, so the sentence is not shown.</p>;
   return <div className="claim-row" key={claim.id}><p>{pieces.map((piece,i)=>{
     const key=piece.match(/^\{([vq][A-Za-z0-9_-]+)\}$/)?.[1];if(!key)return <React.Fragment key={i}>{piece}</React.Fragment>;
     const ref=claim.valueRefs.find(r=>r.ref===key),cell=ref&&bindings?.value(ref);
     return cell&&ref?<ValueChip key={i} value={{key,ref,series:'',period:'',evidenceIds:claim.evidenceIds}} cell={cell} sources={sources} onEvidence={onEvidence} onBoundValue={onBoundValue}/>:<span className="notice" key={i}>{key.startsWith('q')?'Quote unavailable: server display is required':'Value unavailable'}</span>;
   })}</p><CitationChips ids={claim.evidenceIds} sources={sources} onEvidence={onEvidence}/></div>;
 })}</>;
}
