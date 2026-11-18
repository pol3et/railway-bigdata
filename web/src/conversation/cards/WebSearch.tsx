'use client';
import React,{useEffect,useId,useRef,useState} from 'react';
import type {WebSearchReceipt,WebSearchKeepReceipt,WebSearchSearchView} from '../../generated/contracts';
import {Icon} from '../../design/Icon';
import {safeExternal} from '../Chips';
import {sourceDate,sourceText} from '../../evidence/format';

export type WebSearchView=WebSearchSearchView;
export type WebSearchActions={
  onReadWebSearch?:(reportId:string,offerId:string)=>Promise<WebSearchView>;
  onWebSearch?:(reportId:string,offerId:string,offerVersion:number)=>Promise<WebSearchReceipt>;
  onKeepLead?:(reportId:string,leadId:string)=>Promise<WebSearchKeepReceipt>;
};
const unavailable={key_missing:'Web search is not configured.',budget_reached:'Web search limit reached for this report.',unavailable:'Web search unavailable.'};
const receiptErrors:Record<string,string>={BUDGET_REACHED:unavailable.budget_reached,KEY_MISSING:unavailable.key_missing,
 CANCELLED:'Web search cancelled.',TIMEOUT:'Web search timed out.',REQUEST_CONFLICT:'The search offer has changed.',UNAVAILABLE:unavailable.unavailable};

/** Gap offers and answer actions share the same explicit consent boundary. */
export function WebSearchOffer({reportId,offerId,label,consequence,disabled=false,reason='',...actions}:WebSearchActions&{
  reportId:string;offerId:string;label:string;consequence?:string;disabled?:boolean;reason?:string;
}) {
  const [consent,setConsent]=useState(false),id=useId();
  // A read-only report can still restore receipts and availability; there is no
  // executable search to authorize in this view.
  if(!reason&&reportId&&offerId&&actions.onReadWebSearch&&!actions.onWebSearch)return <WebSearch reportId={reportId} offerId={offerId} {...actions}/>;
  const unavailableReason=reason||(!reportId||!actions.onReadWebSearch||!actions.onWebSearch?'This action is unavailable in this view.':'');
  const blocked=disabled||!!unavailableReason;
  return <div className="gap-offer">
    <div className="gap-offer-action"><Icon name="source"/><button type="button" className="chip ask-action" disabled={blocked}
      aria-expanded={consent} aria-controls={id} onClick={()=>setConsent(true)}>{label}</button></div>
    {unavailableReason&&<p className="gap-offer-reason">{unavailableReason}</p>}
    {consent&&<div id={id} className="gap-consent" role="group" aria-label="Web search consent">
      {consequence&&<p>{consequence}</p>}
      <WebSearch reportId={reportId} offerId={offerId} {...actions} onWebSearch={blocked?undefined:actions.onWebSearch}/>
      <button type="button" className="chip" onClick={()=>setConsent(false)}>Close web search</button>
    </div>}
  </div>;
}

export function WebSearch({reportId,offerId,onReadWebSearch,onWebSearch,onKeepLead}:WebSearchActions & {reportId:string;offerId:string}){
  const [view,setView]=useState<WebSearchView>();const [receipt,setReceipt]=useState<WebSearchReceipt>();
  const [keeps,setKeeps]=useState<Record<string,WebSearchKeepReceipt>>({});const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);const inFlight=useRef(false);const keeping=useRef(new Set<string>());
  useEffect(()=>{let live=true;
    onReadWebSearch?.(reportId,offerId).then(v=>{if(live){setView(v);setReceipt(v.attempts.at(-1));setKeeps(Object.fromEntries(v.keeps.map(k=>[k.lead_id,k])));}})
      .catch(e=>{if(live)setError(e.message);});
    return ()=>{live=false;};
  },[reportId,offerId,onReadWebSearch]);
  async function search(){
    if(inFlight.current||receipt||!view||view.availability!=='available'||!onWebSearch)return;
    inFlight.current=true;setBusy(true);setError('');
    try{setReceipt(await onWebSearch(reportId,offerId,view.offer.offer_version));}
    catch(e){setError(e instanceof Error?e.message:'Web search unavailable.');}
    finally{setBusy(false);inFlight.current=false;}
  }
  async function keep(id:string){
    if(keeping.current.has(id)||keeps[id]||!onKeepLead)return;
    keeping.current.add(id);
    try{const r=await onKeepLead(reportId,id);setKeeps(v=>({...v,[id]:r}));}
    catch(e){setError(e instanceof Error?e.message:'Reference could not be saved.');}
    finally{keeping.current.delete(id);}
  }
  return <section className="web-search-panel" aria-label="Web search">
    {!receipt&&<><button disabled={busy||!onWebSearch||!view||view.availability!=='available'} onClick={()=>void search()}>{busy?'Searching…':'Search the web'}</button>
      {view&&view.availability!=='available'&&<p role="status">{unavailable[view.availability]}</p>}</>}
    {error&&<p role="alert">{sourceText(error)}</p>}
    {receipt&&<><h4>Live web leads — not stored evidence</h4>
      <p>These links do not change the checked numbers or establish a cause.</p>
      {receipt.error&&<p role="status">{receiptErrors[receipt.error.code]??unavailable.unavailable}</p>}
      {receipt.status==='running'&&<p role="status">Search is recorded as running. Reopen to check its result; it will not be sent again.</p>}
      {receipt.status==='empty'&&<p>No web leads found.</p>}
      {receipt.status==='partial'&&<p>Some returned leads could not be displayed.</p>}
      <ul className="web-results">{receipt.leads.map(lead=>{const url=safeExternal(lead.url),title=sourceText(lead.title)||'Web result';
       const publisher=sourceText(lead.publisher||'')||(url?new URL(url).hostname:'Publisher unavailable');
       return <li key={lead.lead_id}><article className="web-result">
        <h5>{title}</h5><p className="web-result-meta">{publisher} · {lead.published_at?<time dateTime={lead.published_at} title="Date reported by the search provider">{sourceDate(lead.published_at,false)}</time>:'Date unknown'}</p>
        <p className="web-result-snippet" title={sourceText(lead.snippet)}>{sourceText(lead.snippet)}</p>
        <div className="web-result-actions">{url&&<a className="chip external-chip" href={url} target="_blank" rel="noopener noreferrer" aria-label={`At publisher: ${title} (opens in a new tab)`}>At publisher<Icon name="external"/></a>}
        {keeps[lead.lead_id]?<p role="status">Saved reference; capture pending.</p>:<button className="chip" disabled={!onKeepLead} onClick={()=>void keep(lead.lead_id)}>Keep</button>}</div>
      </article></li>;})}</ul></>}
  </section>;
}
