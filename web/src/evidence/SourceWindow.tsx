'use client';
import React, {useEffect, useRef, useState} from 'react';
import type {SourceViewerSourceTarget as SourceTarget, SourceWindowResponse} from '../generated/contracts';
import {headerLabel} from './format';
import {UNIT_LABELS} from '../generated/display-labels';
export type {SourceViewerSourceTarget as SourceTarget, SourceWindowResponse} from '../generated/contracts';

type Loader=(target:SourceTarget,signal:AbortSignal)=>Promise<SourceWindowResponse>;
const messages:Record<string,string>={
 NOT_STORED:'Stored bytes are unavailable. The capture details and publisher link remain below.',
 DRIVE_UNAVAILABLE:'The retained source drive is unavailable. Try again when it is connected.',
 INTEGRITY_FAILED:'The stored bytes failed their integrity check. This copy cannot be shown.',
 ROW_ABSENT:'The cited row is absent from this capture. No source cell has been invented.',
 LOCATOR_MISMATCH:'The saved locator does not identify one exact cell in this capture.',
 FORMAT_UNSUPPORTED:'This retained format cannot be shown in the statistics viewer.',
 DISPLAY_DENIED:'The display policy does not allow showing the full stored source.',
 TOO_LARGE:'This source exceeds the bounded viewer limit.',
 BUSY:'The source viewer is busy. Try again shortly.',
 TIMEOUT:'Opening this source timed out. Try again.',
 UNAVAILABLE:'This source is unavailable for this report.',
 STORAGE_UNAVAILABLE:'The source service is unavailable. Try again.',
};
async function loadWindow(target:SourceTarget,signal:AbortSignal):Promise<SourceWindowResponse>{
 const query=new URLSearchParams({cell:target.evidence_id,run_id:target.run_id,reading_id:target.reading_id,fetch_id:target.fetch_id});
 const response=await fetch(`/api/editions/${encodeURIComponent(target.edition_id)}/window?${query}`,{signal,cache:'no-store'});
 const result=await response.json();
 if(!response.ok)throw new Error(Object.hasOwn(messages,result.code)?result.code:'STORAGE_UNAVAILABLE');
 if(result.schema_version!==1||Object.keys(target).some(k=>result.target?.[k]!==target[k as keyof SourceTarget])||
    (result.window===null)===(result.unavailable===null))throw new Error('UNAVAILABLE');
 return result;
}

export function SourceWindow({target,load=loadWindow,showIdentity=true}:{target:SourceTarget;load?:Loader;showIdentity?:boolean}){
 const [open,setOpen]=useState(false);const [attempt,setAttempt]=useState(0);
 const [state,setState]=useState<{key:string;result?:SourceWindowResponse;error?:string}>();
 const opener=useRef<HTMLButtonElement>(null);const back=useRef<HTMLButtonElement>(null);const cell=useRef<HTMLTableCellElement>(null);
 const wasOpen=useRef(false);const identity=JSON.stringify(target);const key=identity+':'+attempt;
 useEffect(()=>{if(!open){if(wasOpen.current)opener.current?.focus();wasOpen.current=false;return;}wasOpen.current=true;
  const controller=new AbortController();let current=true;back.current?.focus();
  void load(JSON.parse(identity),controller.signal).then(result=>{if(current)setState({key,result});}).catch(error=>{
   if(current)setState({key,error:messages[error?.message]?error.message:'STORAGE_UNAVAILABLE'});
  });
  return ()=>{current=false;controller.abort();};
 },[open,identity,key,load]);
 const current=state?.key===key?state:undefined;const result=current?.result;const window=result?.window;
 useEffect(()=>{if(open&&window){
  cell.current?.focus({preventScroll:true});
  const alignment:ScrollIntoViewOptions & {container:'nearest'}={block:'center',inline:'center',behavior:'instant',container:'nearest'};
  cell.current?.scrollIntoView?.(alignment);
 }},[open,window]);
 if(!open)return <button className="chip" ref={opener} onClick={()=>{setState(undefined);setOpen(true);}}>Open stored copy</button>;
 const code=current?.error??result?.unavailable?.code;
 return <section className="source-window" aria-label="Stored statistics source">
  <button ref={back} className="source-window-back chip" onClick={()=>setOpen(false)}>Back to source details</button>
  {!current&&<p role="status" className="source-window-loading">Loading retained source…</p>}
  {code&&<><p role="status">{messages[code]??messages.STORAGE_UNAVAILABLE}</p>{(current?.error||result?.unavailable?.retryable)&&<button onClick={()=>setAttempt(n=>n+1)}>Retry stored copy</button>}</>}
  {window&&<>
   <div role="region" aria-label="Retained rows" tabIndex={0} className="source-window-rows">
    <table className="source-window-table">
     <caption>Retained source rows · cited cell outlined</caption>
     <thead><tr>{window.header.map((heading,i)=><th scope="col" title={heading} key={i}>{headerLabel(heading)}</th>)}</tr></thead>
     <tbody>{window.rows.map((row,r)=><tr key={r}>{row.map((value,c)=>{
      const focused=r===window.focus.r&&c===window.focus.c;
      const heading=window.header[c];
      const vocabulary=heading==='unit'||heading==='UNIT'?UNIT_LABELS:heading==='OBS_FLAG'||heading==='OBS_STATUS'?window.flags_legend:undefined;
      const word=value&&vocabulary&&Object.hasOwn(vocabulary,value)?vocabulary[value]:value;
      return <td key={c} ref={focused?cell:undefined} tabIndex={focused?-1:undefined} aria-label={focused?'Cited cell':undefined}
       title={word!==value?value:undefined} aria-description={word!==value?`Publisher code: ${value}`:undefined}
       className={focused?'cited':undefined}>{word}</td>;
     })}</tr>)}</tbody>
    </table>
   </div>
   <p>Units and flags use publisher vocabulary where available; their codes are in tooltips. Other source text and empty cells are preserved.</p>
   <details><summary>Publisher flags</summary><dl>{Object.entries(window.flags_legend).map(([flag,text])=><React.Fragment key={flag}><dt>{flag}</dt><dd>{text}</dd></React.Fragment>)}</dl></details>
  </>}
  {showIdentity&&<details><summary>Technical details</summary><dl className="source-window-identity">{Object.entries(target).map(([name,value])=><React.Fragment key={name}><dt>{name.replaceAll('_',' ')}</dt><dd>{value}</dd></React.Fragment>)}</dl></details>}
 </section>;
}
