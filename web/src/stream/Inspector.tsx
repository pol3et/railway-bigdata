'use client';
import React from 'react';
import type { Inspection } from './types';
export function safeLink(value:string):string|undefined {
  try {const url=new URL(value);return ['http:','https:'].includes(url.protocol)?url.href:undefined;}catch{return undefined;}
}
export function Inspector({data,onClose}:{data:Inspection;onClose:()=>void}){
  return <aside role="dialog" aria-label="Evidence inspector" style={{position:'fixed',right:0,top:0,bottom:0,width:'min(480px, 100vw)',overflowY:'auto',background:'var(--surface, #fff)',color:'var(--ink, #172528)',zIndex:100,padding:24,boxShadow:'0 0 30px #0003'}}>
    <button onClick={onClose} aria-label="Close evidence inspector">Close</button><h2>Source observations</h2>
    {data.calculation!=null && <section><h3>Recorded calculation</h3><pre style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{JSON.stringify(data.calculation,null,2)}</pre><p>Both endpoint observations support this change.</p></section>}
    {data.captures.map((capture,i)=><section key={i} style={{borderTop:'1px solid #ddd',paddingTop:16,overflowWrap:'anywhere'}}>
      <h3>{capture.publisher} · {capture.title}</h3>
      <p>Retained capture · local import</p>
      <dl>{Object.entries({...capture.observation,record_id:capture.record_id,reading_id:capture.reading_id,fetch_id:capture.fetch_id,captured_at:capture.captured_at}).map(([key,value])=><React.Fragment key={key}><dt>{key.replaceAll('_',' ')}</dt><dd>{typeof value==='object'?JSON.stringify(value):String(value??'Not held')}</dd></React.Fragment>)}</dl>
      {safeLink(capture.requested_uri) ? <a href={safeLink(capture.requested_uri)} target="_blank" rel="noreferrer">Publisher source</a>:<span>Publisher link unavailable</span>}
    </section>)}
  </aside>;
}
