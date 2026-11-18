'use client';
import React from 'react';
import type {ApplyAskPatch, Interpretation as Reading} from '../stream/agentic';
import {ActionChip} from './ActionChip';

export type InterpretationProps = {interpretation?: Reading; reportId: string; onApplyAskPatch?: ApplyAskPatch; actionPending?: boolean};
export function Interpretation({interpretation, reportId, onApplyAskPatch, actionPending}: InterpretationProps) {
  if (!interpretation) return null;
  const {understood, corrections, assumptions} = interpretation;
  // Older saved readings included this presentation label in the payload.
  const text = understood?.text.startsWith('Understood as: ')
    ? understood.text.slice('Understood as: '.length) : understood?.text;
  const controls = {reportId, onApplyAskPatch, pending: actionPending};
  return <>
    {understood && <div className="ask-understood"><p><strong>Understood as:</strong> {text}</p>
      {!!understood.notApplied.length && <div aria-label="Not applied"><strong>Not applied</strong>
        <ul>{understood.notApplied.map((item, i) => <li key={i}>{item.text}</li>)}</ul></div>}</div>}
    {!!corrections?.items.length && <div className="ask-corrections" aria-label="Corrections">{corrections.items.map(item =>
      <div className="ask-reading-note" key={item.id}><span>{item.text}</span> <ActionChip {...controls} label="Undo" action={item.undo}/></div>)}</div>}
    {!!assumptions?.items.length && <div className="ask-assumptions" aria-label="Assumptions">{assumptions.items.map(item =>
      <div className="ask-reading-note" key={item.id}><p><strong>Assumption:</strong> {item.text}</p>
        <div className="next-actions">{item.alternatives.map(option => <ActionChip {...controls} key={option.id} {...option}/>)}</div></div>)}</div>}
  </>;
}

// Salvaged from f7b7b3d: native suggestion buttons with pending/error feedback.
// The stored reference is the sole input; the label is display text only.
export function StatisticsSuggestions({interpretation, reportId, onApplyAskPatch, actionPending}: InterpretationProps) {
  const items = interpretation?.suggestions?.items;
  if (!items?.length) return null;
  return <div className="next-actions ask-suggestions" aria-label="Suggested alternatives">{items.map(option =>
    <ActionChip key={option.id} {...option} reportId={reportId} onApplyAskPatch={onApplyAskPatch} pending={actionPending}/>)}</div>;
}
