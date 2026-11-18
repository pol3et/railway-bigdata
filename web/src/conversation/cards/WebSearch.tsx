'use client';
import React,{useEffect,useRef,useState} from 'react';
import type {WebSearchReceipt,WebSearchKeepReceipt,WebSearchSearchView} from '../../generated/contracts';
import {Icon} from '../../design/Icon';
import {safeExternal} from '../Chips';

export type WebSearchView=WebSearchSearchView;
export type WebSearchActions={
  onReadWebSearch?:(reportId:string,offerId:string)=>Promise<WebSearchView>;
  onWebSearch?:(reportId:string,offerId:string,offerVersion:number)=>Promise<WebSearchReceipt>;
  onKeepLead?:(reportId:string,leadId:string)=>Promise<WebSearchKeepReceipt>;
};
const unavailable={key_missing:'Web search is not configured.',budget_reached:'Web search limit reached.',unavailable:'Web search unavailable.'};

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
      {view?.availability==='available'&&<small>{view.budget.provider==='duckduckgo'?'DuckDuckGo · Free':`Tavily · Uses up to ${view.budget.call_credits} credits`} · {view.budget.session_remaining} searches left in this conversation · {view.budget.campaign_searches_remaining} campaign searches left{view.budget.provider==='tavily'&&` · ${view.budget.campaign_remaining} campaign credits left`}</small>}
      {view&&view.availability!=='available'&&<p role="status">{unavailable[view.availability]}</p>}</>}
    {error&&<p role="alert">{error}</p>}
    {receipt&&<><h4>Live web leads — not stored evidence</h4>
      <p>These links do not change the checked numbers or establish a cause.</p>
      {receipt.error&&<p role="status">{receipt.error.message}</p>}
      {receipt.status==='running'&&<p role="status">Search is recorded as running. Reopen to check its result; it will not be sent again.</p>}
      {receipt.status==='empty'&&<p>No web leads found.</p>}
      {receipt.status==='partial'&&<p>Some returned leads could not be displayed.</p>}
      <p>{receipt.usage.usage_known?`${receipt.usage.reported_credits} credits used`:`Charge unknown; ${receipt.usage.reserved_credits} credits remain reserved`}</p>
      <ul>{receipt.leads.map(lead=><li key={lead.lead_id}>
        <a className="chip external-chip" href={safeExternal(lead.url)} target="_blank" rel="noopener noreferrer">{lead.title}<Icon name="external"/></a>
        <p>{lead.publisher} · {lead.published_at?`${lead.published_at.slice(0,10)} (provider estimate)`:'Date unknown'}</p>
        <p>{lead.snippet}</p>
        {keeps[lead.lead_id]?<p role="status">Saved reference; capture pending.</p>:<button disabled={!onKeepLead} onClick={()=>void keep(lead.lead_id)}>Keep</button>}
      </li>)}</ul></>}
  </section>;
}
