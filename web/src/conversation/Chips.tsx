'use client';
import React from 'react';
import {HoverCard} from '../design/HoverCard';
import {Icon} from '../design/Icon';
import type {CellView} from '../generated/contracts';
import type {Segment} from '../stream/types';
import {unitTitle} from '../widgets/format';
import {boundSegment,cellText,sourceFor,type CheckedValue,type SourceGroup} from './answer-model';

export function CitationChips({ids,sources,onEvidence}:{ids:string[];sources:SourceGroup[];onEvidence?:(id:string)=>void}) {
 const groups=[...new Map(ids.map(id=>[sourceFor(id,sources)?.number,{id,source:sourceFor(id,sources)}])).values()];
 return <>{groups.map(({id,source},i)=>{
   if(!source)return <button className="chip citation-chip" key={id} disabled={!onEvidence} onClick={()=>onEvidence?.(id)} aria-label="Open stored source">{i+1}</button>;
   const label=`Source ${source.number}: ${source.publisher}, ${source.title}${source.edition?`, edition ${source.edition}`:''}, ${source.evidenceIds.length} values. Open source`;
   return <HoverCard key={source.number} content={<><strong>{source.publisher}</strong><p>{source.title}</p><small>{source.edition||'Edition unavailable'} · {source.evidenceIds.length} values</small>
     <button onClick={()=>onEvidence?.(id)} disabled={!onEvidence}>Open source</button>
     {source.url&&safeExternal(source.url)&&<a className="chip external-chip" href={safeExternal(source.url)} target="_blank" rel="noopener noreferrer">At publisher<Icon name="external"/></a>}</>}>
     <button type="button" className="chip citation-chip" aria-label={label} disabled={!onEvidence} onClick={()=>onEvidence?.(id)}>{source.number}</button>
   </HoverCard>;
 })}</>;
}
export function safeExternal(value:string) {try{const u=new URL(value);return ['http:','https:'].includes(u.protocol)&&!u.username&&!u.password?u.href:undefined;}catch{return undefined;}}
export function ValueChip({value,cell,sources,onEvidence,onBoundValue}:{value:CheckedValue;cell:CellView;sources:SourceGroup[];onEvidence?:(id:string)=>void;onBoundValue?:(segment:Segment)=>void}) {
 const source=sourceFor(value.evidenceIds[0],sources),text=cellText(cell),status=(cell.status??cell.missing_reason??'Status unavailable').replaceAll('_',' ');
 const label=`${text}, ${value.series} ${value.period}. ${status}. ${source?.publisher??'Stored source'}. Exact value: ${cell.value??'Not reported'} ${unitTitle(cell.unit_label)}. Open source`;
 const open=()=>onBoundValue?onBoundValue(boundSegment(value,cell)):value.evidenceIds[0]&&onEvidence?.(value.evidenceIds[0]);
 return <HoverCard content={<><strong>{text}</strong><p>{value.series} · {value.period}</p><small>{status} · {source?.publisher??'Stored source'}</small><p>Exact value: {cell.value??'Not reported'} {unitTitle(cell.unit_label)}</p><button onClick={open}>Show source</button></>}>
   <button type="button" className="value-chip" data-value-ref={value.ref.ref} aria-label={label} title={`Exact value: ${cell.value??'Not reported'} ${unitTitle(cell.unit_label)}`.trim()} onClick={open}>{text}</button>
 </HoverCard>;
}
