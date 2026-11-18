import React from 'react';
import type {AnswerPart} from '../board/types';
import {Icon} from '../design/Icon';
import {gapTitle} from './answer-model';
export function Gaps({coverage,showDetails=true,renderFetch}:{coverage:AnswerPart['coverage'];showDetails?:boolean;renderFetch?:(id:string,label:string)=>React.ReactNode}) {
 return <div className="coverage-list" aria-label="Coverage">{coverage.map((item,i)=>{
   const gap=item.gap,[summary,...search]=item.detail.split('\n\nSearch details:\n');
   return <div className="gap-callout status-note" data-tone="neutral" key={i}><Icon name={gap?.missingReason==='suppressed'?'lock-dots':item.state==='source_failed'?'alert':'empty'}/><div>
     <strong>{gap&&<small>{gap.metricLabel}</small>}{gapTitle(item)}</strong>{!gap&&<p>{summary}</p>}
     {gap&&gap.missingReason==='suppressed'&&<p>A change across these missing periods cannot be computed.</p>}
     {showDetails&&gap&&<details><summary>Missing values and reasons ({gap.cells.length})</summary><table><thead><tr><th>Period</th><th>Reason</th></tr></thead><tbody>{gap.cells.map((c,n)=><tr key={n}><td>{c.period}</td><td>{c.missingReason??gap.missingReason} · {c.missingDetail}</td></tr>)}</tbody></table></details>}
     {showDetails&&!!search.length&&<details><summary>Search details</summary><p>{search.join('\n\n')}</p></details>}
     {!!item.fetchCandidates?.length&&renderFetch&&<div className="next-actions">{item.fetchCandidates.slice(0,3).map(id=><React.Fragment key={id}>{renderFetch(id,'Fetch source')}</React.Fragment>)}</div>}
   </div></div>;
 })}</div>;
}
