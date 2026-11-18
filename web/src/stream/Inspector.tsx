'use client';
import React, { useEffect, useRef } from 'react';
import type { Inspection } from './types';
import { SourceWindow } from '../evidence/SourceWindow';
import { PassageView } from '../evidence/PassageView';
import { placeLabel, unitTitle } from '../widgets/format';
import {Icon} from '../design/Icon';
export function safeLink(value:string):string|undefined {
  try {const url=new URL(value);return ['http:','https:'].includes(url.protocol)?url.href:undefined;}catch{return undefined;}
}
export function Inspector({data,onClose}:{data:Inspection;onClose:()=>void}){
  const calculation=data.calculation as {formula?:string;arguments?:{from_period?:string;to_period?:string}}|undefined;
  const close=useRef<HTMLButtonElement>(null);const closeRef=useRef(onClose);closeRef.current=onClose;
  // Focus the panel on open and close it with Escape, returning focus to where the user was.
  useEffect(()=>{const previous=document.activeElement as HTMLElement|null;close.current?.focus();
    const key=(event:KeyboardEvent)=>{if(event.key==='Escape')closeRef.current();};window.addEventListener('keydown',key);
    return ()=>{window.removeEventListener("keydown",key);previous?.focus?.();};},[]);
  return <>
    <div className="inspector-scrim" aria-hidden="true" onClick={onClose}/>
    <aside className="stream-inspector" role="dialog" aria-label="Evidence inspector">
    <header className="inspector-header"><h2>Source observations</h2>
      <button ref={close} className="inspector-close" onClick={onClose} aria-label="Close evidence inspector">Close</button></header>
    {calculation && <section className="inspector-card"><h3>Recorded calculation</h3><p>{calculation.arguments?.to_period} minus {calculation.arguments?.from_period} <code>{calculation.formula}</code></p><p className="inspector-muted">Both endpoint observations support this change.</p></section>}
    {!!data.unavailableSources && <div className="status-note" data-tone="warning" role="status"><span className="status-icon" aria-hidden="true">!</span>
      <strong>Some source details are unavailable.</strong><p>Other sources remain usable.</p></div>}
    {data.documents?.map(entry=><PassageView key={JSON.stringify(entry.target)} entry={entry}/>)}
    {data.captures.map((capture,i)=>{const o=capture.observation;return <section key={i} className="inspector-capture">
      <h3>{capture.publisher} · {capture.title}</h3><p className="inspector-muted">Retained capture · local import</p>
      {capture.artifact_available === false && <div className="status-note" data-tone="neutral" role="status"><span className="status-icon" aria-hidden="true">i</span>
        <strong>Original capture unavailable</strong><p>Preserved observation metadata is shown.</p></div>}
      <dl className="inspector-fields">{Object.entries({Metric:o.metric,Country:o.geo?placeLabel(String(o.geo)):o.geo,Period:o.period_key,Value:o.value_num,Unit:o.unit?unitTitle(String(o.unit)):o.unit,Status:o.status??o.value_status,'Captured at':capture.captured_at}).map(([key,value])=><div key={key}><dt>{key}</dt><dd>{String(value??'Not held')}</dd></div>)}</dl>
      {capture.source_target && <SourceWindow key={JSON.stringify(capture.source_target)} target={capture.source_target}/>}
      <p className="inspector-link">{safeLink(capture.requested_uri) ? <a className="chip external-chip" href={safeLink(capture.requested_uri)} target="_blank" rel="noreferrer">Publisher source<Icon name="external"/></a>:<span>Publisher link unavailable</span>}</p>
      <details><summary>Capture identity</summary><dl className="inspector-identity">{Object.entries({'record id':capture.record_id,'reading id':capture.reading_id,'fetch id':capture.fetch_id}).map(([key,value])=><div key={key}><dt>{key}</dt><dd>{String(value)}</dd></div>)}</dl></details>
    </section>;})}
  </aside></>;
}
