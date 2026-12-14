'use client';
import React,{useEffect,useRef,useState} from 'react';
import type {Inspection} from '../stream/types';
import {SourceWindow} from './SourceWindow';
import {PassageView} from './PassageView';
import {groupDigits,placeLabel,periodLabel,sentenceCase,unitLabel} from '../widgets/format';
import {Icon} from '../design/Icon';
import {safeLink,sourceDate,sourceText} from './format';
export {safeLink} from './format';

export function EvidencePanel({data,onClose}:{data:Inspection;onClose:()=>void}) {
 const heading=useRef<HTMLHeadingElement>(null),close=useRef(onClose);close.current=onClose;
 const mounted=useRef(false);
 const opener=useRef<HTMLElement|null>(null);
 const [selected,setSelected]=useState<number|null>(null),[copyStatus,setCopyStatus]=useState('');
 const entries=[...data.captures.map(capture=>({capture,document:undefined})),...(data.documents??[]).map(document=>({capture:undefined,document}))];
 const entry=entries.length===1?entries[0]:selected===null?undefined:entries[selected];
 useEffect(()=>{mounted.current=true;opener.current??=data.opener??document.activeElement as HTMLElement;heading.current?.focus({preventScroll:true});
  const escape=(event:KeyboardEvent)=>{if(event.key==='Escape'&&!event.defaultPrevented&&!document.querySelector('[role="dialog"]')){event.preventDefault();close.current();}};
  window.addEventListener('keydown',escape);
  return ()=>{mounted.current=false;window.removeEventListener('keydown',escape);const target=opener.current;queueMicrotask(()=>{if(!mounted.current&&target?.isConnected)target.focus({preventScroll:true});});};
 },[]);
 useEffect(()=>{if(data.opener)opener.current=data.opener;setSelected(null);setCopyStatus('');heading.current?.focus({preventScroll:true});},[data.opener,data.captures]);
 async function copyCitation(){
  const capture=entry?.capture,o=capture?.observation??{},doc=entry?.document?.resolution;
  const text=capture?[capture.publisher,capture.title,[placeLabel(String(o.geo??'')),periodLabel(String(o.period_key??''))].filter(Boolean).join(' · '),
   groupDigits(String(o.value_num??'Not reported'))+' '+unitLabel(o.unit),`Captured ${sourceDate(capture.captured_at)}`,safeLink(capture.requested_uri)].filter(Boolean).join('. ')
   :[doc?.source.publisher_label,doc?.source.title,doc?.quote_exact,doc&&safeLink(doc.publisher_url)].filter(Boolean).join('. ');
  try{await navigator.clipboard.writeText(text);setCopyStatus('Citation copied.');}catch{setCopyStatus('Citation could not be copied. Try again.');}
 }
 const capture=entry?.capture,o=capture?.observation??{};
 const title=sourceText(String(capture?.title??''));
 const codeTitle=!!title&&!title.includes(' ')&&title.includes('_');
 const calculation=data.calculation as {formula?:string;arguments?:{from_period?:string;to_period?:string}}|undefined;
 return <section className="evidence-panel" role="region" aria-label="Evidence" aria-busy={data.loading||undefined}
  onKeyDown={event=>{if(event.key==='Escape'&&!event.defaultPrevented&&!document.querySelector('[role="dialog"]')){
   event.preventDefault();event.stopPropagation();close.current();
  }}}>
  <header className="evidence-header"><button type="button" className="chip" onClick={onClose}><Icon name="arrow-left"/>Conversation</button>
   <h2 ref={heading} tabIndex={-1}>Evidence</h2><button type="button" className="evidence-close" aria-label="Close evidence" onClick={onClose}><Icon name="close"/></button></header>
  <div className="evidence-content">
   {!!data.guards?.length&&<section aria-label="Evidence guards"><h3>Evidence guards</h3><ul>{data.guards.map((g,i)=><li key={i}>{g.name} · {g.outcome}</li>)}</ul></section>}
   {data.loading&&<p role="status">Opening source details…</p>}
   {!!data.unavailableSources&&<div className="evidence-notice"><p>Some source details are unavailable. Other sources remain usable.</p>{data.retry&&<button onClick={data.retry}>Retry source details</button>}</div>}
   {!data.loading&&!entries.length&&!data.unavailableSources&&<p>No source details are held for this citation.</p>}
   {calculation&&<section className="evidence-calculation"><h3>Recorded calculation</h3><p>{calculation.arguments?.to_period} minus {calculation.arguments?.from_period}</p><p>Both endpoint observations support this change.</p></section>}
   {entries.length>1&&!entry&&<ul className="evidence-source-list">{entries.map((item,i)=><li key={i}><button className="evidence-source-choice chip" onClick={()=>setSelected(i)}>
    <Icon name="source"/><span><strong>{sourceText(String(item.capture?.publisher??item.document?.resolution.source.publisher_label??'Stored source'))}</strong>
     <span>{sourceText(String(item.capture?.title??item.document?.resolution.source.title??'Source details'))}</span><small>{item.capture?'1 observation':'1 passage'}</small></span><Icon name="chevron"/>
   </button></li>)}</ul>}
   {entries.length>1&&entry&&<button className="chip" onClick={()=>setSelected(null)}><Icon name="arrow-left"/>All sources</button>}
   {capture&&<>
    <section className="evidence-value"><h3>{[o.geo&&placeLabel(String(o.geo)),o.period_key&&periodLabel(String(o.period_key))].filter(Boolean).join(' · ')||'Source value'}</h3>
     <p className="evidence-number">{o.value_num==null?'Not reported':groupDigits(String(o.value_num))}</p><p title={o.unit}>{unitLabel(o.unit)}</p>
     <span className="evidence-status">{sentenceCase(String(o.status??o.value_status??o.missing_reason??'Status not held').replaceAll('_',' '))}</span></section>
    <section className="evidence-source"><p className="evidence-publisher">{sourceText(String(capture.publisher??'Publisher not held'))}</p><h3>{codeTitle?'Statistics source':title||'Stored source'}</h3>
     {codeTitle&&<code className="evidence-code">{title}</code>}
     <dl><div><dt>Edition</dt><dd>{capture.edition_ref??capture.edition??'Not held'}</dd></div><div><dt>Captured</dt><dd>{sourceDate(capture.captured_at)}</dd></div>
      <div><dt>Retention</dt><dd>{capture.artifact_available===true?'Stored copy kept':capture.artifact_available===false?'Original capture unavailable':'Retention not held'}</dd></div></dl>
     {capture.artifact_available===false&&<p>Preserved observation metadata is shown.</p>}
    </section>
    {capture.source_target&&<SourceWindow key={JSON.stringify(capture.source_target)} target={capture.source_target} showIdentity={false}/>}
    <div className="evidence-actions">{safeLink(capture.requested_uri)?<a className="chip external-chip" href={safeLink(capture.requested_uri)} target="_blank" rel="noopener noreferrer" aria-label={`At publisher: ${sourceText(String(capture.publisher??'source'))} (opens in a new tab)`}>At publisher<Icon name="external"/></a>:<span>Publisher link unavailable</span>}
     <button className="chip" onClick={()=>void copyCitation()}><Icon name="copy"/>Copy citation</button></div>
   </>}
   {entry?.document&&<><PassageView entry={entry.document} showIdentity={false}/><button className="chip" onClick={()=>void copyCitation()}><Icon name="copy"/>Copy citation</button></>}
   <p role="status" className="evidence-copy-status">{copyStatus}</p>
   {!!entries.length&&<details className="evidence-technical"><summary>Technical details</summary>
    {data.captures.map((c,i)=><dl key={i}>{Object.entries({'record id':c.record_id,'reading id':c.reading_id,'fetch id':c.fetch_id,metric:c.observation?.metric,...c.source_target}).filter(([,value])=>value!=null).map(([key,value])=><div key={key}><dt>{key.replaceAll('_',' ')}</dt><dd>{String(value)}</dd></div>)}</dl>)}
    {data.documents?.map((d,i)=><dl key={i}>{Object.entries(d.target).map(([key,value])=><div key={key}><dt>{key.replaceAll('_',' ')}</dt><dd>{String(value)}</dd></div>)}</dl>)}
    {calculation?.formula&&<p>Formula: <code>{calculation.formula}</code></p>}
   </details>}
  </div>
 </section>;
}
