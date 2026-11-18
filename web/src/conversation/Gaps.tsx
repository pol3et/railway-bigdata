'use client';
import React,{useId,useState} from 'react';
import type {AnswerPart} from '../board/types';
import {Icon} from '../design/Icon';
import {gapTitle} from './answer-model';
import {placeLabel} from '../widgets/format';
import {isChipAction} from '../stream/agentic';
import {ActionChip} from './ActionChip';
import type {InterpretationProps} from './Interpretation';
import {WebSearch,type WebSearchActions} from './cards/WebSearch';

type GapOffer=NonNullable<AnswerPart['gapOffers']>['items'][number];
type Controls=WebSearchActions&Partial<InterpretationProps>;
function matches(offer:GapOffer,gap:NonNullable<AnswerPart['coverage'][number]['gap']>) {
 const m=offer.metadata;
 if(m.frequency!==gap.frequency)return false;
 if(m.addresses.length)return m.addresses.some(a=>a.metricId===gap.metricId&&a.geo===gap.geo&&a.bindingId===gap.bindingId&&gap.cells.some(c=>c.period===a.period&&c.field===a.field));
 return m.kind==='common_interval'&&m.bindingId===gap.bindingId&&m.geos.includes(gap.geo);
}
function Offer({offer,version,...controls}:Controls&{offer:GapOffer;version:string}) {
 const [consent,setConsent]=useState(false),id=useId();
 const {metadata:m,action,webOfferId}=offer,isWeb=m.kind==='web_discovery';
 const unsupported=version!=='statistics-gap-offers/1'||m.version!=='statistics-gap-offer/1';
 const reason=unsupported?'This saved offer has changed. Reopen the report for checked choices.':
   (isWeb?!webOfferId:!isChipAction(action))?'This saved offer is unavailable. Reopen the report for checked choices.':
   !controls.reportId|| (isWeb?!controls.onReadWebSearch||!controls.onWebSearch:!controls.onApplyAskPatch)?'This action is unavailable in this view.':'';
 const disabled=!!reason||controls.actionPending;
 return <div className="gap-offer">
   <div className="gap-offer-action"><Icon name={isWeb?'source':m.kind==='common_interval'?'locate':'arrow-right'}/>
     {isWeb?<button type="button" className="chip ask-action" disabled={disabled} aria-expanded={consent} aria-controls={id} onClick={()=>setConsent(true)}>{m.label}</button>:
       action?<ActionChip action={action} label={m.label} reportId={controls.reportId??''} onApplyAskPatch={controls.onApplyAskPatch} pending={disabled}/>:
         <button type="button" className="chip ask-action" disabled>{m.label}</button>}
   </div>
   {!isWeb&&<p className="gap-offer-detail">{m.publisher}: {m.definition} {m.consequence}</p>}
   {reason&&<p className="gap-offer-reason">{reason}</p>}
   {isWeb&&consent&&webOfferId&&<div id={id} className="gap-consent" role="group" aria-label="Web search consent">
     <p>{m.consequence}</p>
     <WebSearch reportId={controls.reportId??''} offerId={webOfferId} onReadWebSearch={controls.onReadWebSearch}
       onWebSearch={!disabled&&consent?controls.onWebSearch:undefined} onKeepLead={controls.onKeepLead}/>
     <button type="button" className="chip" onClick={()=>setConsent(false)}>Close web search</button>
   </div>}
 </div>;
}
export function Gaps({coverage,gapOffers,linkedView,showDetails=true,renderFetch,...controls}:Controls&{coverage:AnswerPart['coverage'];gapOffers?:AnswerPart['gapOffers'];linkedView?:AnswerPart['linkedView'];showDetails?:boolean;renderFetch?:(id:string,label:string)=>React.ReactNode}) {
 return <>
 {linkedView&&<div className="linked-source-view" role="group" aria-label="Separate source view">
   <p><strong>{linkedView.publisher}</strong>: {linkedView.definition}</p>
   <div className="gap-offer-action"><Icon name="arrow-left"/><ActionChip action={linkedView.returnAction} label="Return to original answer" reportId={controls.reportId??''} onApplyAskPatch={controls.onApplyAskPatch} pending={controls.actionPending||linkedView.version!=='statistics-linked-view/1'}/></div>
 </div>}
 <div className="coverage-list" aria-label="Coverage">{coverage.map((item,i)=>{
   const gap=item.gap,[summary,...search]=item.detail.split('\n\nSearch details:\n');
   return <div className="gap-callout status-note" data-tone="neutral" key={i}><Icon name={gap?.missingReason==='suppressed'?'lock-dots':item.state==='source_failed'?'alert':'empty'}/><div>
     <strong>{gap&&<small>{gap.metricLabel}</small>}{gapTitle(item)}</strong>{!gap&&<p>{summary}</p>}
     {gap&&gap.missingReason==='suppressed'&&<p>A change across these missing periods cannot be computed.</p>}
     {gap&&!!gapOffers?.items.some(o=>matches(o,gap))&&<div className="gap-offers" role="group" aria-label={`Options for ${placeLabel(gap.geo)}, ${gap.ranges.map(r=>r.from===r.to?r.from:`${r.from}–${r.to}`).join(', ')}`}>
       {gapOffers.items.filter(o=>matches(o,gap)).slice(0,3).map((offer,n)=><Offer key={offer.action?.patchRef??offer.webOfferId??n} offer={offer} version={gapOffers.version} {...controls}/>)}
     </div>}
     {showDetails&&gap&&<details><summary>Missing values and reasons ({gap.cells.length})</summary><table><thead><tr><th>Period</th><th>Reason</th></tr></thead><tbody>{gap.cells.map((c,n)=><tr key={n}><td>{c.period}</td><td>{c.missingReason??gap.missingReason} · {c.missingDetail}</td></tr>)}</tbody></table></details>}
     {showDetails&&!!search.length&&<details><summary>Search details</summary><p>{search.join('\n\n')}</p></details>}
     {!!item.fetchCandidates?.length&&renderFetch&&<div className="next-actions">{item.fetchCandidates.slice(0,3).map(id=><React.Fragment key={id}>{renderFetch(id,'Fetch source')}</React.Fragment>)}</div>}
   </div></div>;
 })}</div></>;
}
