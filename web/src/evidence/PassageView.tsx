'use client';
import React, {useEffect,useState} from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import {Icon} from '../design/Icon';
import type {InternalPortsEvidenceResolution as EvidenceResolution,SourceViewerDocumentTarget,SourceViewerDocumentInspection} from '../generated/contracts';

export type DocumentTarget=SourceViewerDocumentTarget;
export type DocumentInspection=SourceViewerDocumentInspection;
type Loader=(url:string,signal:AbortSignal)=>Promise<string>;
function safeLink(value:string):string|undefined {
 try {const u=new URL(value);return ['http:','https:'].includes(u.protocol)&&!u.username&&!u.password?u.href:undefined;}catch{return undefined;}
}
function allowed(r:EvidenceResolution){return r.strength!=='generated'&&r.display!=='link_only'&&r.retention!=='metadata_only';}
export function pageUrl({target:t,resolution:r}:DocumentInspection):string|undefined {
 const v=r.viewer_payload;
 if(!allowed(r)||r.display!=='full'||r.retention!=='original_bytes'||v.kind!=='document'||!v.image_sha_view||!v.locator.page)return undefined;
 const query=new URLSearchParams({size:'view',evidence:t.evidence_id,run_id:t.run_id,passage_id:t.passage_id,read_handle:t.read_handle,start:String(t.start),end:String(t.end)});
 return `/api/artifacts/${encodeURIComponent(r.artifact_sha)}/pages/${v.locator.page}?${query}`;
}
async function loadPage(url:string,signal:AbortSignal):Promise<string>{
 const response=await fetch(url,{signal,cache:'no-store'});
 if(!response.ok||response.headers.get('content-type')?.split(';')[0]!=='image/png')throw new Error('unavailable');
 const blob=await response.blob();if(blob.size>20*1024*1024)throw new Error('too_large');
 return URL.createObjectURL(blob);
}
function release(url:string){if(url.startsWith('blob:')&&typeof URL.revokeObjectURL==='function')URL.revokeObjectURL(url);}

export function PassageView({entry,loadImage=loadPage}:{entry:DocumentInspection;loadImage?:Loader}){
 const {resolution:r,target:t}=entry;const v=r.viewer_payload;const permitted=allowed(r);const url=pageUrl(entry);
 const identity=JSON.stringify(entry);const [open,setOpen]=useState(false);
 const [state,setState]=useState<{key:string;image?:string;error?:boolean}>();
 useEffect(()=>{
  if(!open||!url)return;
  const abort=new AbortController();let active=true;let image:string|undefined;
  void loadImage(url,abort.signal).then(value=>{if(!active){release(value);return;}image=value;setState({key:identity,image:value});})
   .catch(()=>{if(active)setState({key:identity,error:true});});
  return ()=>{active=false;abort.abort();if(image)release(image);};
 },[open,url,identity,loadImage]);
 const current=state?.key===identity?state:undefined;const publisher=safeLink(r.publisher_url);
 const quote=permitted?r.quote_exact:null;
 return <section aria-label="Cited document" style={{overflowWrap:'anywhere',minWidth:0}}>
  <h3>{r.source.title||'Stored report'}</h3><p>{r.source.publisher_label||'Unknown publisher'} · {r.strength.replaceAll('_',' ')}</p>
  {quote!==null?<blockquote style={{whiteSpace:'pre-wrap'}}>{quote}</blockquote>:<p role="status">Quotation unavailable under this source policy.</p>}
  {publisher&&<a className="chip external-chip" href={publisher} target="_blank" rel="noreferrer">At publisher <Icon name="external"/></a>}
  <dl><dt>Captured</dt><dd>{r.known_from||'Unknown'}</dd><dt>Stored</dt><dd>{r.stored_at||'Unknown'}</dd><dt>Processed</dt><dd>{r.processed_at||'Unknown'}</dd></dl>
  {url?<Dialog.Root open={open} onOpenChange={value=>{setState(undefined);setOpen(value);}}>
   <Dialog.Trigger asChild><button>Open stored page</button></Dialog.Trigger>
   <Dialog.Portal><Dialog.Overlay style={{position:'fixed',inset:0,background:'var(--scrim)',zIndex:200}}/>
    <Dialog.Content style={{position:'fixed',inset:'min(3vw, 32px)',background:'var(--surface, white)',color:'var(--ink, #172528)',zIndex:201,padding:16,overflowY:'auto',maxWidth:'100vw'}}>
     <Dialog.Title>{r.source.title||'Stored report'} · page {v.kind==='document'?v.locator.page:''}</Dialog.Title>
     <Dialog.Description>The highlighted region locates the server-resolved quotation.</Dialog.Description>
     <Dialog.Close asChild><button aria-label="Close stored page">Close</button></Dialog.Close>
     <blockquote style={{whiteSpace:'pre-wrap'}}>{quote}</blockquote>
     {!current&&<p role="status">Loading stored page…</p>}
     {current?.error&&<p role="status">Stored page unavailable. The saved quotation and publisher link remain available.</p>}
     {current?.image&&v.kind==='document'&&<div style={{position:'relative',width:'100%',maxWidth:960,margin:'auto'}}>
      <img src={current.image} alt={`Stored report page ${v.locator.page}`} style={{display:'block',width:'100%',height:'auto'}}/>
      {v.locator.boxes_norm.map(([x0,y0,x1,y1],i)=><div key={i} aria-label="Highlighted passage" style={{position:'absolute',left:`${x0*100}%`,top:`${y0*100}%`,width:`${(x1-x0)*100}%`,height:`${(y1-y0)*100}%`,border:'2px solid #935a00',background:'#ffd24a44',pointerEvents:'none',boxSizing:'border-box'}}/>)}
     </div>}
     {publisher&&<p><a className="chip external-chip" href={publisher} target="_blank" rel="noreferrer">At publisher <Icon name="external"/></a></p>}
    </Dialog.Content></Dialog.Portal>
  </Dialog.Root>:permitted&&v.kind!=='news'&&<p role="status">Stored page unavailable. The saved quotation and publisher link remain available.</p>}
  <details><summary>Citation identity</summary><dl><dt>Passage</dt><dd>{t.passage_id}</dd><dt>Code-point span</dt><dd>{t.start}–{t.end}</dd></dl></details>
 </section>;
}
