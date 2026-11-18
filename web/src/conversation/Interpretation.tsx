'use client';
import React from 'react';
import type {ApplyAskPatch, Interpretation as Reading} from '../stream/agentic';
import {ActionChip} from './ActionChip';

export type InterpretationProps = {interpretation?: Reading; reportId: string; onApplyAskPatch?: ApplyAskPatch; actionPending?: boolean; onChangeReading?:(text:string)=>void};
// These are the host's fixed confirmation labels (runtime/loop/offers.py), not
// alternatives. This only suppresses redundant presentation; it never reads an Ask
// or changes the meaning/action of a request.
const confirmations=new Set(['Keep annual frequency','Keep this period','Keep this country set','Keep the published aggregate','Keep this reading']);
const notAppliedReasons:Record<string,string>={unsupported_operation:'This calculation is not supported.',not_understood:'This part of the question could not be resolved. Please clarify it.',territory_not_held:'This territory was left out of the reading. Choose a listed country or clarify it.',no_such_breakdown:'The requested breakdown could not be resolved. Choose a checked alternative.',no_such_measure:'The requested measure could not be resolved. Choose a checked alternative.'};
export function NotApplied({interpretation}:Pick<InterpretationProps,'interpretation'>) {
 const items=interpretation?.understood?.notApplied;
 if(!items?.length)return null;
 return <div className="not-applied-note" aria-label="Not applied"><strong>Not applied</strong><ul>{items.map((item,i)=><li key={i}>{item.text} <span>{notAppliedReasons[item.why]??'This part was not applied. Please clarify the requested scope.'}</span></li>)}</ul></div>;
}
export function Interpretation({interpretation, reportId, onApplyAskPatch, actionPending, onChangeReading, timeline=false}: InterpretationProps&{timeline?:boolean}) {
  if (!interpretation) return null;
  const {understood, corrections, assumptions} = interpretation;
  // Older saved readings included this presentation label in the payload.
  const text = understood?.text.startsWith('Understood as: ')
    ? understood.text.slice('Understood as: '.length) : understood?.text;
  const controls = {reportId, onApplyAskPatch, pending: actionPending};
  const Row=timeline?'li':'div';
  return <>
    {understood && <Row className="ask-understood"><div><p><strong>Understood as:</strong> <span role="list" aria-label="Reading">{text?.split('; ').map((word,i,words)=><React.Fragment key={i}><span role="listitem" className="reading-chip">{word}</span>{i<words.length-1?'; ':''}</React.Fragment>)}</span></p>
      {!timeline&&<NotApplied interpretation={interpretation}/>}</div></Row>}
    {corrections?.items.map(item => <Row className="ask-reading-note" aria-label="Corrections" key={item.id}><span>{item.text}</span> <ActionChip {...controls} label="Undo" action={item.undo}/></Row>)}
    {assumptions?.items.map(item => {const options=item.alternatives.filter(option=>!confirmations.has(option.label));return <Row className="ask-reading-note" aria-label="Assumptions" key={item.id}><div><p><strong>Assumption:</strong> {item.text}</p>
        <button className="chip" type="button" onClick={()=>onChangeReading?onChangeReading(text??item.text):document.getElementById('followup')?.focus()}>Change</button>
        {!!options.length&&<details><summary>Alternatives</summary><div className="next-actions">{options.map(option => <ActionChip {...controls} key={option.id} {...option}/>)}</div></details>}</div></Row>;})}
  </>;
}

// Salvaged from f7b7b3d: native suggestion buttons with pending/error feedback.
// The stored reference is the sole input; the label is display text only.
export function StatisticsSuggestions({interpretation, reportId, onApplyAskPatch, actionPending}: InterpretationProps) {
  const items = interpretation?.suggestions?.items;
  if (!items?.length) return null;
  return <div className="next-actions ask-suggestions" aria-label="Suggested alternatives">{items.slice(0,3).map(option =>
    <ActionChip key={option.id} {...option} reportId={reportId} onApplyAskPatch={onApplyAskPatch} pending={actionPending}/>)}</div>;
}
