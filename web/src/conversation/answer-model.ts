import type {AnswerBindings, AnswerPart, WidgetPart} from '../board/types';
import type {CellView, StatisticsSummary, StreamClientSource} from '../generated/contracts';
import type {Display, Segment} from '../stream/types';
import {groupDigits, placeLabel, unitLabel} from '../widgets/format';

export type ValueRef = AnswerPart['claims'][number]['valueRefs'][number];
export type SummarySegment = {kind:'text';text:string} | {kind:'value';ref:ValueRef;series:string;period:string;evidenceIds:string[]}
  | {kind:'resolved_value';text:string;ref:ValueRef;series:string;period:string;unit:string;qualification:string;evidenceIds:string[]}
  | {kind:'citation';evidenceIds:string[]};
export type SourceGroup = {number:number;publisher:string;title:string;edition:string;url?:string;evidenceIds:string[]};
export type CheckedValue = {key:string;ref:ValueRef;series:string;period:string;evidenceIds:string[]};

export function cellText(cell:CellView) {
  if(cell.value===null) return cell.missing_reason==='suppressed'?'Suppressed':cell.display;
  return `${groupDigits(cell.display)}${cell.unit_label?` ${unitLabel(cell.unit_label)}`:''}`;
}
export function groupSources(sources:StreamClientSource[], answer?:AnswerPart, widgets:WidgetPart[]=[]):SourceGroup[] {
  const groups:SourceGroup[]=[];
  const add=(id:string,publisher:string,title:string,edition:string,url?:string)=>{
    if(groups.some(g=>g.evidenceIds.includes(id)))return;
    let group=groups.find(g=>g.publisher===publisher&&g.title===title&&g.edition===edition);
    if(!group){group={number:groups.length+1,publisher,title,edition,url,evidenceIds:[]};groups.push(group);}
    group.evidenceIds.push(id);
  };
  for(const s of sources)add(s.evidenceId,s.publisher,s.title,s.editionRef,s.publisherUrl);
  for(const w of widgets)for(const cell of w.cells)for(const c of cell.citations)add(c.evidence_id,c.publisher,c.title,c.edition);
  for(const c of answer?.claims??[])for(const id of c.evidenceIds)add(id,'Stored source','Source details','');
  for(const sentence of answer?.summary?.sentences??[])for(const segment of sentence.segments)
    if(segment.kind!=='text')for(const id of segment.evidence_ids)add(id,'Stored source','Source details','');
  return groups;
}
export function sourceFor(id:string,groups:SourceGroup[]) {return groups.find(g=>g.evidenceIds.includes(id));}
function sameRef(value:unknown,ref:ValueRef):boolean {
  if(!value||typeof value!=='object')return false;
  const r=value as Record<string,unknown>;
  return r.handle===ref.handle&&(r.row_id??r.rowId)===ref.rowId&&r.column===ref.column;
}
export function answerBindings(widgets:WidgetPart[],display?:Display,provided?:AnswerBindings):AnswerBindings {
  return {quote:ref=>provided?.quote(ref),value:ref=>{
    // Explicit bindings remain authoritative, including an unavailable result.
    if(provided)return provided.value(ref);
    const segment=display?.claims.flatMap(c=>c.segments).find(s=>s.kind==='value'&&sameRef(s.ref,ref));
    // The display endpoint may carry an unformatted Value rather than CellView.
    // Use the matching widget's checked presentation in that case.
    if(segment?.cell&&typeof segment.cell.display==='string')return segment.cell;
    const matches=widgets.filter(w=>w.spec?.sources.some(s=>s.handle===ref.handle)).flatMap(w=>w.renderTables.main.filter(r=>r.row_id===ref.rowId).map(row=>({w,row})))
      .filter(({row})=>typeof row.values['_vw_cell_'+ref.column]==='number');
    const cells=matches.map(({w,row})=>w.cells[Number(row.values['_vw_cell_'+ref.column])]);
    const first=cells[0];
    // A chart and a table can present the same frozen result. Accept identical
    // checked cells across views; never choose between conflicting values.
    return first&&cells.every(cell=>JSON.stringify(cell)===JSON.stringify(first))?first:undefined;
  }};
}
export function checkedValues(answer:AnswerPart,widgets:WidgetPart[]):CheckedValue[] {
  const all:CheckedValue[]=[];const seen=new Set<string>();
  const add=(ref:ValueRef,series:string,period:string,evidenceIds:string[])=>{
    const key=JSON.stringify([ref.handle,ref.rowId,ref.column]);if(seen.has(key))return;seen.add(key);all.push({key,ref,series,period,evidenceIds});
  };
  const rows=widgets.flatMap(w=>w.renderTables.main);
  for(const claim of answer.claims)for(const ref of claim.valueRefs){
    const row=rows.find(r=>r.row_id===ref.rowId);
    add(ref,placeLabel(String(row?.values._vw_series??row?.values.geo??'')),String(row?.values._vw_x??row?.values.period??''),claim.evidenceIds);
  }
  for(const coverage of answer.coverage)if(coverage.gap)for(const gap of coverage.gap.cells){
    if(!gap.handle||!gap.rowId)continue;
    const row=rows.find(r=>r.row_id===gap.rowId);
    add({ref:'v1',handle:gap.handle,rowId:gap.rowId,column:gap.field},placeLabel(coverage.gap.geo),gap.period,row?.evidence_ids??[]);
  }
  return all;
}
/** Adapt the checked contract for both screen and clipboard; never resolve or format numbers. */
export function resolvedSummary(summary:StatisticsSummary):SummarySegment[][] {
  return summary.sentences.slice(0,3).map(sentence=>{
    const field=(name:string)=>sentence.segments.find(s=>s.kind==='value_ref'&&s.field===name);
    const text=(name:string)=>{const s=field(name);return s?.kind==='value_ref'?s.text:'';};
    return sentence.segments.map(s=>{
      if(s.kind==='citation_ref')return {kind:'citation',evidenceIds:s.evidence_ids};
      if(s.kind==='text'||s.field!=='value')return {kind:'text',text:s.text};
      return {kind:'resolved_value',text:s.text,ref:{ref:s.ref.ref,handle:s.ref.handle,rowId:s.ref.row_id,column:s.ref.column},
        evidenceIds:s.evidence_ids,series:text('subject'),period:text('period'),unit:text('unit'),qualification:text('qualification')};
    });
  });
}
export function summaryFromNotes(answer:AnswerPart,widgets:WidgetPart[],bindings:AnswerBindings):SummarySegment[][] {
  // The clipboard's existing entry point shares the stored summary. Only old
  // answers without this field reach the historical annotation fallback below.
  if(answer.summary)return resolvedSummary(answer.summary);
  const checked=checkedValues(answer,widgets),sentences:SummarySegment[][]=[];
  for(const w of widgets)for(const annotation of w.renderTables.annotations){
    const v=annotation.values;if(v._vw_kind!=='summary'||typeof v._vw_series_label!=='string'||typeof v._vw_first_period!=='string'||typeof v._vw_last_period!=='string')continue;
    const series=placeLabel(v._vw_series_label),first=checked.find(c=>c.series===series&&c.period===v._vw_first_period),last=checked.find(c=>c.series===series&&c.period===v._vw_last_period);
    if(!first||!last||!bindings.value(first.ref)||!bindings.value(last.ref))continue;
    // Endpoint identity and exact value must agree with the server's annotation.
    if(bindings.value(first.ref)!.value!==v._vw_first_value||bindings.value(last.ref)!.value!==v._vw_last_value)continue;
    const value=(c:CheckedValue):SummarySegment=>({kind:'value',ref:c.ref,series:c.series,period:c.period,evidenceIds:c.evidenceIds});
    const sentence:SummarySegment[]=[{kind:'text',text:`${series}: `},value(first),{kind:'text',text:` in ${first.period}`}];
    const lastCell=bindings.value(last.ref)!;
    // A missing end value is explained by the gap callout; never read it as a quantity ("to Suppressed").
    if(first.period!==last.period)sentence.push(lastCell.value==null
      ?{kind:'text',text:`; no published value for ${last.period}`}
      :{kind:'text',text:' to '},...(lastCell.value==null?[]:[value(last),{kind:'text' as const,text:` in ${last.period}`}]));
    sentence.push({kind:'text',text:'.'},{kind:'citation',evidenceIds:[...new Set([...first.evidenceIds,...last.evidenceIds])]});
    sentences.push(sentence);if(sentences.length===3)return sentences;
  }
  return sentences;
}
export function summaryText(sentences:SummarySegment[][],bindings:AnswerBindings,sources:SourceGroup[]):string {
  const cited=new Set<number>();
  const text=sentences.map(sentence=>sentence.map(s=>{
    if(s.kind==='text')return s.text;
    if(s.kind==='resolved_value')return s.text;
    if(s.kind==='value'){const c=bindings.value(s.ref);return c?cellText(c):'Value unavailable';}
    const numbers=[...new Set(s.evidenceIds.map(id=>sourceFor(id,sources)?.number).filter((n):n is number=>!!n))];
    return numbers.map(n=>{cited.add(n);return ` [${n}]`;}).join('');
  }).join('')).join(' ');
  return text+(cited.size?'\n\n'+sources.filter(s=>cited.has(s.number)).map(s=>`[${s.number}] ${s.publisher} · ${s.title}${s.edition?` · ${s.edition}`:''}${s.url?` · ${s.url}`:''}`).join('\n'):'');
}
export function claimsText(answer:AnswerPart,bindings:AnswerBindings,sources:SourceGroup[],display?:Display):string {
  if(answer.answerType==='clarification')return [...new Set([clarificationText(answer),
    ...(answer.question?.options.map(option=>[option.label,option.consequence].filter(Boolean).join(': '))??[]),
    ...answer.limitations,answer.limitation?.message])].filter(Boolean).join('\n\n');
  if(answer.summary)return summaryText(resolvedSummary(answer.summary),bindings,sources);
  const cited=new Set<number>();
  const body=answer.claims.slice(0,3).flatMap(claim=>{
    const resolved=display?.claims.find(c=>c.claim_id===claim.id);
    const pieces=claim.text.split(/(\{[vq][A-Za-z0-9_-]+\})/g);
    if(!resolved&&pieces.some(p=>!/^\{[vq][A-Za-z0-9_-]+\}$/.test(p)&&/\p{N}/u.test(p)))return [];
    const text=resolved?resolved.segments.map(s=>s.kind==='quote'?s.text:s.kind==='value'?groupDigits(placeLabel(s.text)):placeLabel(s.text)).join(''):
      pieces.map(p=>{const key=p.match(/^\{([vq][A-Za-z0-9_-]+)\}$/)?.[1];if(!key)return p;const ref=claim.valueRefs.find(r=>r.ref===key),cell=ref&&bindings.value(ref);return cell?cellText(cell):'Value unavailable';}).join('');
    const ids=[...new Set([...claim.evidenceIds,...resolved?.segments.flatMap(s=>s.evidence_ids??[])??[]])];
    const numbers=[...new Set(ids.map(id=>sourceFor(id,sources)?.number).filter((n):n is number=>!!n))];
    return [text+numbers.map(n=>{cited.add(n);return ` [${n}]`;}).join('')];
  }).join(' ');
  return body+(cited.size?'\n\n'+sources.filter(s=>cited.has(s.number)).map(s=>`[${s.number}] ${s.publisher} · ${s.title}${s.edition?` · ${s.edition}`:''}${s.url?` · ${s.url}`:''}`).join('\n'):'');
}
/** Historical clarification events carry their question in limitations. */
export function clarificationText(answer:AnswerPart):string|undefined {
  return answer.question?.text||answer.limitations[0]||answer.limitation?.message;
}
export function boundSegment(value:CheckedValue,cell:CellView):Segment {
  return {kind:'value',text:cellText(cell),ref:{handle:value.ref.handle,row_id:value.ref.rowId,column:value.ref.column},cell,evidence_ids:value.evidenceIds};
}
export function gapTitle(item:AnswerPart['coverage'][number]):string {
  const gap=item.gap;if(!gap){const labels:Record<string,string>={not_covered:'Not in the data held',not_observed:'Searched; nothing matched',source_failed:'The source could not be read',not_known_at_date:'Nothing captured before that date',pending_fetch:'Fetch pending',insufficient_evidence:'Insufficient evidence',refused:'Operation refused'};return labels[item.state]??item.scope;}
  const periods=gap.ranges.map(r=>r.from===r.to?r.from:`${r.from}–${r.to}`).join(', ');
  // Keep exact disjoint ranges, while the host distinguishes calculation inputs,
  // rolling windows and publisher periods.
  if(['incomplete_period','suppressed'].includes(gap.missingReason)&&item.detail)return `${placeLabel(gap.geo)}, ${periods}: ${item.detail}`;
  const reasons:Record<string,string>={suppressed:`${gap.publisher} suppressed these values.`,not_observed:'These values were not reported.',not_covered:'These values are not in the data held.',source_failed:'The source could not be read.',not_applicable:'These values do not apply.',not_yet_published:'These values have not been published yet.',outside_span:'These periods are outside the available range.',not_known_at_date:'These values were not known at that date.',undefined_calculation:'This calculation is undefined.',undefined_precision:'The available precision cannot support this calculation.',below_coverage_floor:'Too few values were reported.',incomplete_period:'These periods are incomplete.'};
  return `${placeLabel(gap.geo)}, ${periods}: ${reasons[gap.missingReason]??item.detail}`;
}
