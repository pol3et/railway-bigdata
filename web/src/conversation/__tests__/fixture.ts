// UI fixture over the existing recorded Eurostat CSV. Scope IDs/stream events are synthetic.
import {readFileSync} from 'node:fs';
import {answer as baseAnswer, widget as baseWidget, cell, source, part, progress, run} from '../../board/__tests__/fixtures';
import {action} from '../../stream/agentic-fixtures';
import type {AnswerBindings, ShellPart} from '../../board/types';

export function chatFixture() {
  const csv = readFileSync(new URL('../../../../tests/fixtures/K/rail_pa_total.csv', import.meta.url), 'utf8');
  const records = csv.trim().split(/\r?\n/).slice(1).map(line => line.split(','))
    .filter(r => r[3] === 'THS_PAS' && ['AT','HU'].includes(r[4]) && r[5] >= '2010' && r[5] <= '2020');
  const widget = baseWidget(); widget.spec!.title = 'Rail passengers, Austria and Hungary';
  widget.spec!.sources[0].handle='result';
  widget.cells = records.map(r => ({...cell(r[6] || null), unit_label:'THS_PAS',
    missing_reason: r[6] ? null : 'suppressed' as const, display:r[6] || 'Suppressed',
    citations:[{evidence_id:`ev-${r[4]}-${r[5]}`, kind:'table_cell' as const, publisher:'Eurostat',
      title:'Rail passengers by country', edition:'2026', known_from:'2026-10-29', locator_summary:`${r[4]}, ${r[5]}`,
      open_route:'https://ec.europa.eu/eurostat/databrowser/view/rail_pa_total/default/table'}]}));
  widget.renderTables.main = records.map((r,i) => ({row_id:`${r[4]}:${r[5]}`, values:{geo:r[4],period:r[5],value:r[6]||null,
    _vw_series:r[4],_vw_x:r[5],_vw_column:'value',_vw_cell_value:i,_vw_y:r[6]||null,_vw_unit:'THS_PAS',_vw_render_hash:'a'.repeat(64),_vw_widget_id:widget.widgetId,_vw_version:widget.version,_vw_row_id:`${r[4]}:${r[5]}`},
    cells:{},evidence_ids:[`ev-${r[4]}-${r[5]}`]}));
  widget.renderTables.annotations = ['AT','HU'].map(geo => {
    const rows = records.filter(r => r[4] === geo);
    return {row_id:`summary-${geo}`,cells:{},evidence_ids:[],values:{_vw_kind:'summary',
      _vw_series_label:geo==='AT'?'Austria':'Hungary',_vw_first_period:'2010',_vw_last_period:'2020',
      _vw_first_value:rows[0][6],_vw_last_value:rows.at(-1)![6]||null,_vw_unit_label:'thousand passengers'}};
  });
  const answer = baseAnswer(); answer.verdicts=[]; answer.limitations=[]; answer.status='partial';
  answer.claims=records.filter(r=>r[6]).map((r,i)=>({id:`cell-${i}`,relation:'observed',text:'The checked value is {v1}.',
    valueRefs:[{ref:'v1',handle:'result',rowId:`${r[4]}:${r[5]}`,column:'value'}],quoteRefs:[],evidenceIds:[`ev-${r[4]}-${r[5]}`],corroboratedBy:[],independence:null}));
  answer.coverage=[{scope:'Rail passengers · Hungary',state:'partial',detail:'Eurostat suppressed these values.',fetchCandidates:[],
    gap:{version:'statistics-gap/1',metricId:'rail.passengers',metricLabel:'Rail passengers',geo:'HU',bindingId:'eurostat-passengers',
      bindingVersionId:'v1',publisher:'Eurostat',frequency:'A',missingReason:'suppressed',ranges:[{from:'2015',to:'2020'}],
      cells:records.filter(r=>!r[6]).map(r=>({period:r[5],field:'value',handle:'result',rowId:`HU:${r[5]}`,
        missingReason:'suppressed',missingDetail:'Withheld by publisher',cellFlags:[]}))}}];
  const sources = records.map(r=>({...source,kind:'table_cell' as const,evidenceId:`ev-${r[4]}-${r[5]}`,sourceId:`src-${r[4]}-${r[5]}`,
    publisher:'Eurostat',title:'Rail passengers by country',editionRef:'2026',publisherUrl:'https://ec.europa.eu/eurostat/databrowser/view/rail_pa_total/default/table'}));
  const parts: ShellPart[] = [part('progress',progress),part('understood',{storedAskRef:action.storedAskRef,
    text:'Understood as: Rail passengers; Austria; Hungary; 2010–2020; Yearly.',notApplied:[],focusClaimIds:[]}),
    ...sources.map(s=>part('source',s,s.evidenceId)),part('widget',widget),part('answer',answer),part('run',{...run,status:'partial',latencyMs:14000})];
  const bindings:AnswerBindings={value:ref=>{const row=widget.renderTables.main.find(row=>row.row_id===ref.rowId);return row?widget.cells[Number(row.values['_vw_cell_'+ref.column])]:undefined;},quote:()=>undefined};
  return {answer,widget,sources,parts,bindings};
}
