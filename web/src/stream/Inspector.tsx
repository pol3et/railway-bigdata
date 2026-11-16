'use client';
import React from 'react';
import type { Inspection } from './types';
import { SourceWindow } from '../evidence/SourceWindow';
import { PassageView } from '../evidence/PassageView';
export function safeLink(value:string):string|undefined {
  try {const url=new URL(value);return ['http:','https:'].includes(url.protocol)?url.href:undefined;}catch{return undefined;}
}
export function Inspector({data,onClose}:{data:Inspection;onClose:()=>void}){
  const calculation=data.calculation as {formula?:string;arguments?:{from_period?:string;to_period?:string}}|undefined;
  return <aside className="stream-inspector" role="dialog" aria-label="Evidence inspector" style={{position:'fixed',right:0,top:0,bottom:0,width:'min(480px, 100vw)',overflowY:'auto',background:'var(--surface, #fff)',color:'var(--ink, #172528)',zIndex:100,padding:24,boxShadow:'0 0 30px #0003'}}>
    <button onClick={onClose} aria-label="Close evidence inspector">Close</button><h2>Source observations</h2>
    {calculation && <section><h3>Recorded calculation</h3><p>{calculation.arguments?.to_period} minus {calculation.arguments?.from_period} ({calculation.formula})</p><p>Both endpoint observations support this change.</p></section>}
    {!!data.unavailableSources && <p role="status">Some source details are unavailable. Other sources remain usable.</p>}
    {data.documents?.map(entry=><PassageView key={JSON.stringify(entry.target)} entry={entry}/>)}
    {data.captures.map((capture,i)=>{const o=capture.observation;return <section key={i} style={{borderTop:'1px solid #ddd',paddingTop:16,marginTop:16,overflowWrap:'anywhere'}}>
      <h3>{capture.publisher} · {capture.title}</h3><p>Retained capture · local import</p>
      {capture.artifact_available === false && <p role="status">Original capture unavailable; preserved observation metadata is shown.</p>}
      <dl>{Object.entries({Metric:o.metric,Country:o.geo,Period:o.period_key,Value:o.value_num,Unit:o.unit,Status:o.status??o.value_status,'Captured at':capture.captured_at}).map(([key,value])=><React.Fragment key={key}><dt>{key}</dt><dd>{String(value??'Not held')}</dd></React.Fragment>)}</dl>
      {capture.source_target && <SourceWindow key={JSON.stringify(capture.source_target)} target={capture.source_target}/>}
      {safeLink(capture.requested_uri) ? <a href={safeLink(capture.requested_uri)} target="_blank" rel="noreferrer">Publisher source</a>:<span>Publisher link unavailable</span>}
      <details><summary>Capture identity</summary><dl>{Object.entries({'record id':capture.record_id,'reading id':capture.reading_id,'fetch id':capture.fetch_id}).map(([key,value])=><React.Fragment key={key}><dt>{key}</dt><dd>{String(value)}</dd></React.Fragment>)}</dl></details>
    </section>;})}
  </aside>;
}
