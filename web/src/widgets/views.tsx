'use client';
import React, { useContext, useEffect, useId, useRef, useState } from 'react';
import type { ExecutionRow, ViewAccessibleTable } from '../generated/contracts';
import type { ViewRendererProps } from '../generated/view-module';
import { Value } from './Value';
import { markFor, selectionFor } from './selection';
import { themeTokens } from './theme';
import { useResolvedTheme } from '../design/useTheme';
import { annotationText, periodLabel, placeLabel, roundPercents, unitLabel } from './format';
import * as adapter from './adapter/vega';
import {TileContext} from '../board/TileContext';
import {SourceIcon} from './SourceIcon';
import {ArrivalContext} from '../design/motion';

function fieldOf(layer: ViewRendererProps['ir']['layers'][number]) {
  const text = layer.encoding.text;
  return text && 'field' in text ? text.field : null;
}
function cellOf(props: ViewRendererProps, row: ExecutionRow, field: string) {
  const index = row.values['_vw_cell_' + field];
  return typeof index === 'number' ? props.cells[index] : undefined;
}
function evidenceHighlight(props:ViewRendererProps,row:ExecutionRow) {
  return (props.highlight??[]).some(mark=>mark.widget_id===row.values._vw_widget_id&&mark.version===row.values._vw_version&&mark.row_id===row.row_id);
}
function open(props: ViewRendererProps, row: ExecutionRow, layerId: string, field: string | null,
  kind: 'point' | 'row' | 'cell' = 'cell') {
  props.onSelect(selectionFor(row, kind, field));
  props.onOpenMark(markFor(row, layerId, field));
}
function SourceButton({props, row, field, layerId = 'main', kind = field === null ? 'row' : 'cell'}: {
  props: ViewRendererProps; row: ExecutionRow; field: string | null; layerId?: string; kind?: 'point' | 'row' | 'cell';
}) {
  return <button type="button" className="vw-source" aria-label={`Source for ${placeLabel(String(row.values._vw_label || row.values._vw_subject || row.row_id))}${field ? ', ' + field : ''}`}
    title={`Source for ${placeLabel(String(row.values._vw_label || row.values._vw_subject || row.row_id))}`}
    onClick={() => open(props, row, layerId, field, kind)}><SourceIcon/></button>;
}
// A unit in words, keeping the publisher code available on hover.
export function Unit({code}: {code: string | null | undefined}) {
  const words = unitLabel(code);
  return words && words !== code ? <span title={`Unit code: ${code}`}>{words}</span> : <>{code ?? ""}</>;
}
function Notes({props}: {props: ViewRendererProps}) {
  const tile=useContext(TileContext);
  if(tile)return null; // Tile owns the expandable caption; standalone views keep notes.
  return <>{props.tables.annotations.filter(r => r.values._vw_kind !== 'reference_line').map(row =>
    <p className="vw-note" key={row.row_id} data-kind={row.values._vw_kind}>{roundPercents(annotationText(row.values)).map((piece, i) =>
      piece.exact ? <span key={i} title={`Exact: ${piece.exact}`}>{piece.text}</span> : <React.Fragment key={i}>{piece.text}</React.Fragment>)}</p>)}</>;
}

export function TableView(props: ViewRendererProps) {
  const columns = props.ir.layers.filter(l => l.mark === 'cell' || l.mark === 'quote').map(layer => ({layer, field: fieldOf(layer)}))
    .filter((c): c is {layer: typeof c.layer; field: string} => c.field !== null);
  // Exact fallback for a newer/unsupported chart: use stored fields, never calculations.
  const fields = columns.length ? columns : Object.keys(props.tables.main[0]?.values ?? {}).filter(k => !k.startsWith('_vw_'))
    .map(field => ({field, layer: {id: 'main', mark: 'cell'}}));
  if (!props.tables.main.length) return <Empty/>;
  return <div className="vw-view"><div className="vw-table-scroll" tabIndex={0} role="region" aria-label="Data table">
    <table className="vw-table"><thead><tr>{fields.map(({field}) => <th key={field} scope="col">{field.replaceAll('_', ' ')}
      {cellOf(props, props.tables.main[0], field)?.unit_label && <small className="vw-unit-heading"><Unit code={cellOf(props, props.tables.main[0], field)!.unit_label}/></small>}
    </th>)}<th scope="col">Evidence</th></tr></thead>
      <tbody>{props.tables.main.map(row => <tr key={row.row_id} data-row-id={row.row_id} data-evidence-highlight={evidenceHighlight(props,row)||undefined} data-focus={row.values._vw_highlight === 'selected' || undefined}>
        {fields.map(({field, layer}, index) => {
          const cell = cellOf(props, row, field);
          const text = String(row.values[field] ?? '—');
          const content = cell ? <Value cell={cell}/> : layer.mark === 'quote' ? text : placeLabel(text);
          return <td key={field} className={cell ? 'vw-numeric' : ''}>
            {layer.mark === 'quote' ? <blockquote>{content}</blockquote> : content}
            {index === 0 && row.values._vw_highlight === 'selected' && <span className="vw-focus-badge">Focus country</span>}
            {cell && <SourceButton props={props} row={row} field={field} layerId={layer.id}/>}
          </td>;
        })}<td><SourceButton props={props} row={row} field={null}/></td>
      </tr>)}</tbody></table></div><Notes props={props}/></div>;
}

export function KeyNumberView(props: ViewRendererProps) {
  if (!props.tables.main.length) return <Empty/>;
  if (props.tables.main.length !== 1) return <Failure message="A key number needs exactly one explicitly selected row."/>;
  const row = props.tables.main[0];
  const field = String(row.values._vw_column ?? '');
  const cell = cellOf(props, row, field);
  if (!cell) return <Failure message="The saved value is unavailable."/>;
  // Place and period in words, with the stored label (codes) kept as the title.
  const label = String(row.values._vw_label ?? '');
  const series = row.values._vw_series ? placeLabel(String(row.values._vw_series)) : '';
  const period = row.values._vw_x ? periodLabel(String(row.values._vw_x)) : '';
  const words = [series, period].filter(Boolean).join(' · ') || placeLabel(label);
  return <div className="vw-key vw-view">
    <div className="vw-key-figure">
      <p className="vw-eyebrow" title={words !== label ? label : undefined}>{words}</p>
      <div className={`vw-key-value ${cell.value === null ? 'vw-key-missing' : ''}`}><Value cell={cell}/></div>
      {cell.unit_label && <p className="vw-unit"><Unit code={cell.unit_label}/></p>}
    </div>
    <div className="vw-key-foot"><SourceButton props={props} row={row} field={field} kind="point"/><Notes props={props}/></div>
  </div>;
}

const roleLabels: Record<string, string> = {promise: 'Promise', outcome: 'Outcome', condition: 'Condition',
  forecast: 'Forecast', observation: 'Observation', context: 'Context'};
export function ComparisonView(props: ViewRendererProps) {
  if (!props.tables.main.length) return <Empty/>;
  const layer = props.ir.layers[0];
  const textField = fieldOf(layer);
  const subjects = [...new Set(props.tables.main.map(row => String(row.values._vw_subject ?? '')))];
  const roles = Object.keys(roleLabels).filter(role => props.tables.main.some(row => row.values.statement_role === role));
  return <div className="vw-view"><div className="vw-comparison">
    {subjects.map(subject => <section key={subject} aria-label={placeLabel(subject)}>
      <h3>{placeLabel(subject)}</h3><div className="vw-role-grid">
        {roles.map(role => {
          const row = props.tables.main.find(r => r.values._vw_subject === subject && r.values.statement_role === role);
          const cell = row && textField ? cellOf(props, row, textField) : undefined;
          return <article className="vw-role" key={role}><h4>{roleLabels[role]}</h4>
            {row ? <><div className="vw-statement">{cell ? <><Value cell={cell}/><p className="vw-unit"><Unit code={cell.unit_label}/></p></> : <blockquote>{String(row.values[textField ?? 'statement'] ?? 'Statement unavailable')}</blockquote>}</div>
              <p className="vw-provenance">{String(row.values.publisher ?? '')}{row.values.date ? <> · <time>{String(row.values.date)}</time></> : ''}</p>
              {row.values.verdict && <p className="vw-badge">{String(row.values.verdict).replaceAll('_', ' ')}</p>}
              <SourceButton props={props} row={row} field={textField}/></> : <p className="vw-note">No statement held</p>}
          </article>;
        })}
      </div></section>)}
  </div><Notes props={props}/></div>;
}

function GapNotes(props: ViewRendererProps) {
  const rows = props.tables.main.filter(row => row.values._vw_missing || row.values._vw_partial);
  if (!rows.length) return null;
  // Only grouping and formatting already materialized facts. No values are summed.
  const groups = new Map<string, ExecutionRow[]>();
  for (const row of rows) {
    const key = JSON.stringify([row.values._vw_series, row.values._vw_missing, row.values._vw_description]);
    groups.set(key, [...(groups.get(key) ?? []), row]);
  }
  return <ul className="vw-gap-notes" aria-label="Coverage and missing data">{[...groups].map(([key, group]) => {
    const row = group[0], term = String(row.values._vw_missing ?? 'partial');
    const field = String(row.values._vw_column ?? '');
    const cell = cellOf(props, row, field);
    return <li key={key} className={`vw-gap-note ${term === 'partial' ? '' : `vw-${term}`}`}>
      <span><strong>{placeLabel(String(row.values._vw_series))} </strong>
        {group.map(item => String(item.values._vw_x)).join(', ')} — {cell ? <Value cell={cell}/> : String(row.values._vw_description ?? '')}</span>
    </li>;
  })}</ul>;
}

// The chart box is sized by CSS (it flexes inside the tile); the SVG never sizes it.
// Fallback to the host-supplied size only where layout is unavailable (server, tests).
function chartSize(container: HTMLElement, fallback: ViewRendererProps['size']) {
  return {width: Math.max(160, Math.floor(container.clientWidth || fallback.width)),
    height: Math.max(MIN_CHART_HEIGHT, Math.floor(container.clientHeight || fallback.height))};
}
const MIN_CHART_HEIGHT = 96;

export function ChartView(props: ViewRendererProps) {
  const arrival = useContext(ArrivalContext);
  const tile=useContext(TileContext);
  const theme = useResolvedTheme();
  const element = useRef<HTMLDivElement>(null), current = useRef(props);
  const handle = useRef<adapter.ChartHandle | null>(null), frame = useRef(0);
  const [error, setError] = useState(''), [ready, setReady] = useState(false);
  current.current = props;
  // At most one live resize per animation frame. A size change never rebuilds the view.
  const schedule = useRef(() => {});
  schedule.current = () => {
    if (frame.current || typeof requestAnimationFrame === 'undefined') return;
    frame.current = requestAnimationFrame(() => {
      frame.current = 0;
      const live = handle.current, container = element.current;
      if (!live || !container) return;
      void adapter.resize(live, chartSize(container, current.current.size))
        .then(() => {if (handle.current === live) adapter.highlight(live, current.current.highlight);})
        .catch(e => {if (handle.current === live) setError(e instanceof Error ? e.message : 'Chart unavailable');});
    });
  };
  useEffect(() => {
    const container = element.current;
    if (!container || !props.tables.main.length) return;
    let cancelled = false, instance: adapter.ChartHandle | undefined;
    setReady(false); setError('');
    void adapter.render(props.ir, props.tables, {...themeTokens(container), ...props.tokens}, container, chartSize(container, current.current.size)).then(result => {
      instance = result;
      if (cancelled) {adapter.dispose(result); return;}
      handle.current = result;
      adapter.on(result, 'open', ({row, layerId, column}) => open(current.current, row, layerId, column, 'point'));
      adapter.highlight(result, current.current.highlight);
      if (arrival) adapter.animateArrival(result, arrival);
      setReady(true);
      schedule.current(); // the box may have changed while the view was compiling
    }).catch(e => {if (!cancelled) setError(e instanceof Error ? e.message : 'Chart unavailable');});
    const observer = typeof ResizeObserver === 'undefined' ? undefined : new ResizeObserver(() => schedule.current());
    observer?.observe(container);
    return () => {cancelled = true; observer?.disconnect(); if (frame.current) cancelAnimationFrame(frame.current); frame.current = 0;
      if (instance) adapter.dispose(instance); handle.current = null;};
  }, [props.ir, props.tables, props.tokens, theme]);
  useEffect(() => schedule.current(), [props.size.width, props.size.height]);
  useEffect(() => {if (handle.current) adapter.highlight(handle.current, props.highlight);}, [props.highlight]);
  if (!props.tables.main.length) return <Empty/>;
  return <div className="vw-view vw-chart-view" data-error={error || undefined}>
    {error && <><Failure message="This view is not available in this build. The exact table is shown below."/><TableView {...props}/></>}
    <div className="vw-chart" ref={element} data-ready={ready} hidden={!!error} aria-label="Chart" inert={tile?.valuesOpen||undefined}/>
    {!tile&&<div className="vw-chart-notes"><GapNotes {...props}/><Notes props={props}/></div>}
    <ValuesAndSources props={props}/>
  </div>;
}

// The visible panel is collapsed; a separate hidden table stays in the accessibility tree.
function ValuesAndSources({props}: {props: ViewRendererProps}) {
  const tile=useContext(TileContext);
  const scroller = useRef<HTMLDivElement>(null);
  const section=useRef<HTMLElement>(null),toggle=useRef<HTMLButtonElement>(null);
  const returnFocus=useRef<HTMLElement|null>(null),wasOpen=useRef(false);
  const [scroll, setScroll] = useState<'none' | 'start' | 'middle' | 'end'>('none');
  const [localOpen,setLocalOpen]=useState(false);
  const open=tile?.valuesOpen??localOpen, setOpen=tile?.setValuesOpen??setLocalOpen;
  const count = props.tables.main.length;
  useEffect(()=>{
    if(open&&!wasOpen.current){returnFocus.current=document.activeElement as HTMLElement;toggle.current?.focus();}
    if(!open&&wasOpen.current&&section.current?.contains(document.activeElement))returnFocus.current?.focus();
    wasOpen.current=open;
  },[open]);
  useEffect(() => {
    const box = scroller.current;
    if (!box) return;
    let frame = 0;
    const measure = () => {
      frame = 0;
      const overflow = box.scrollHeight - box.clientHeight > 1;
      const next = !overflow ? 'none' : box.scrollTop <= 1 ? 'start'
        : box.scrollTop + box.clientHeight >= box.scrollHeight - 1 ? 'end' : 'middle';
      setScroll(previous => previous === next ? previous : next);
    };
    const queue = () => {
      if (frame) return;
      if (typeof requestAnimationFrame === 'undefined') measure(); else frame = requestAnimationFrame(measure);
    };
    measure();
    box.addEventListener('scroll', queue, {passive: true});
    const observer = typeof ResizeObserver === 'undefined' ? undefined : new ResizeObserver(queue);
    observer?.observe(box);
    const table = box.querySelector('table');
    if (table) observer?.observe(table);
    return () => {box.removeEventListener('scroll', queue); observer?.disconnect(); if (frame) cancelAnimationFrame(frame);};
  }, [count, open]);
  const id = useId();
  const accessible=describe(props.tables).table;
  return <><div className="sr-only"><table aria-label="Chart data"><thead><tr>{accessible.headers.map(h=><th scope="col" key={h}>{h}</th>)}</tr></thead>
    <tbody>{accessible.rows.map((row,i)=><tr key={i}>{row.map((value,j)=><td key={j}>{value}</td>)}</tr>)}</tbody></table></div>
    <section ref={section} className="vw-data" data-open={open || undefined} data-scroll={scroll} aria-label="Values and sources"
      onKeyDown={event=>{if(event.key==='Escape'&&open){event.preventDefault();event.stopPropagation();setOpen(false);}}}>
    <button ref={toggle} type="button" className="vw-data-toggle" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
      <span className="vw-data-chevron" aria-hidden="true"/>
      <span className="vw-data-title">{open?'Chart':'Values and sources'}</span>
      <span className="vw-data-count">{count} value{count === 1 ? '' : 's'}{open && (scroll === 'start' || scroll === 'middle')
        ? <span className="vw-scroll-hint"> · scroll for more</span> : null}</span></button>
    <div className="vw-data-body" id={id} hidden={!open}>
      <div className="vw-table-scroll" ref={scroller} tabIndex={0} role="region" aria-label={`Values and sources, ${count} rows`}>
        <table className="vw-table"><thead><tr><th scope="col">Series / period</th><th scope="col">Value</th><th scope="col">Evidence</th></tr></thead>
          <tbody>{props.tables.main.map(row => {const field = String(row.values._vw_column ?? ''); const cell = cellOf(props, row, field);
            return <tr key={row.row_id} data-row-id={row.row_id} data-evidence-highlight={evidenceHighlight(props,row)||undefined} data-focus={row.values._vw_highlight === 'selected' || undefined}><th scope="row">{placeLabel(String(row.values._vw_label))}
              {row.values._vw_highlight === 'selected' && <span className="vw-focus-badge">Focus country</span>}</th><td>{cell && <Value cell={cell}/>}</td>
              <td><SourceButton props={props} row={row} field={field}/></td></tr>;})}</tbody></table></div>
    </div>
  </section></>;
}

export function Empty() {return <div className="vw-state" role="status"><span aria-hidden="true">∅</span><strong>No rows to show</strong><p>This result contains no values or statements.</p></div>;}
export function Failure({message}: {message: string}) {return <div className="vw-state vw-error" role="alert"><span aria-hidden="true">!</span><strong>View unavailable</strong><p>{message}</p></div>;}
export function Skeleton() {return <div className="vw-state vw-skeleton" role="status"><strong>Preparing view…</strong><p>The saved result will appear here.</p></div>;}

export function describe(tables: ViewRendererProps['tables']): {summary: string; table: ViewAccessibleTable} {
  const headers = Object.keys(tables.main[0]?.values ?? {}).filter(k => !k.startsWith('_vw_'));
  const summary = tables.annotations.filter(row => row.values._vw_kind === 'summary').map(row => annotationText(row.values)).join(' ');
  const rows = tables.main.map(row => headers.map(field => {
    const c = row.cells[field];
    return c ? c.value ?? c.missing_detail ?? String(c.missing_reason).replaceAll('_', ' ') : placeLabel(String(row.values[field] ?? '—'));
  }));
  return {summary: summary || (tables.main.length ? 'Stored values and statements, with source details for each row.' : 'No rows to show.'), table: {headers, rows}};
}
