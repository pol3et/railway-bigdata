'use client';
import React, {useId, useState} from 'react';
import type {RendererHost,WidgetPart} from './types';
import {periodLabel} from '../widgets/format';
import {SourceIcon} from '../widgets/SourceIcon';

function storedDate(value:string) {
  const date=new Date(value);
  return Number.isNaN(date.getTime())?'':new Intl.DateTimeFormat('en-GB',{day:'numeric',month:'short',year:'numeric',timeZone:'UTC'}).format(date);
}
function Chip({label,children,onClick,card}:{label:string;children:React.ReactNode;onClick?:()=>void;card?:React.ReactNode}) {
  const id=useId();
  const [dismissed,setDismissed]=useState(false);
  return <span className="tile-provenance" data-dismissed={dismissed||undefined} onMouseEnter={()=>setDismissed(false)} onFocus={()=>setDismissed(false)}
    onKeyDown={event=>{if(event.key==='Escape'){setDismissed(true);event.stopPropagation();}}}>
    {onClick?<button type="button" className="tile-chip" aria-label={`${label}. Open source`} aria-describedby={id} onClick={onClick}>{children}</button>
      :<span className="tile-chip" tabIndex={0} aria-label={label} aria-describedby={id}>{children}</span>}
    <span id={id} role="tooltip" className="tile-provenance-card">{card??label}</span>
  </span>;
}
export function Provenance({widget,host}:{widget:WidgetPart;host?:RendererHost}) {
  const citations=[...new Map(widget.cells.flatMap(cell=>cell.citations).map(c=>[c.evidence_id,c])).values()];
  const datasets=new Map<string,typeof citations>();
  for(const citation of citations) {
    const key=JSON.stringify([citation.publisher,citation.title,citation.edition,storedDate(citation.known_from)]);
    datasets.set(key,[...(datasets.get(key)??[]),citation]);
  }
  // An x axis may be a country/rank; only stored period fields describe time.
  const periods=[...new Set(widget.renderTables.main.map(row=>row.values.period??row.values.period_key)
    .filter((value):value is string=>typeof value==='string'))].sort((a,b)=>a.localeCompare(b,undefined,{numeric:true}));
  const period=periods.length>1?`${periodLabel(periods[0])}–${periodLabel(periods.at(-1)!)}`:periodLabel(periods[0]??'');
  const firstAction=citations.map(c=>host?.sourceAction?.(widget,c.evidence_id)).find(Boolean);
  return <>
    {citations.length?[...datasets].map(([key,group])=>{
      const c=group[0],date=storedDate(c.known_from), action=group.map(c=>host?.sourceAction?.(widget,c.evidence_id)).find(Boolean);
      const label=[c.publisher,c.title,c.edition&&`Edition ${c.edition}`,date&&`Stored ${date}`,period&&`Period ${period}`].filter(Boolean).join(' · ');
      return <Chip key={key} label={label} onClick={action} card={<><b>{c.publisher}</b><span>{c.title}</span>{c.edition&&<span>Edition {c.edition}</span>}{date&&<span>Stored {date}</span>}{period&&<span>Period {period}</span>}</>}><SourceIcon/><span><strong>{c.publisher}</strong> · {c.title}</span></Chip>;
    }):widget.spec?.sources.map(source=><Chip key={source.id} label={[source.label,storedDate(source.known_from)&&`Stored ${storedDate(source.known_from)}`].filter(Boolean).join(' · ')}>{source.label}</Chip>)}
    {period&&<Chip label={`Period ${period}`} onClick={firstAction}>{period}</Chip>}
    {[...new Set((citations.length?citations:widget.spec?.sources??[]).map(c=>storedDate(c.known_from)).filter(Boolean))].map(date=>
      <Chip key={date} label={`Source snapshot stored ${date}`} onClick={firstAction}>Stored {date}</Chip>)}
  </>;
}
