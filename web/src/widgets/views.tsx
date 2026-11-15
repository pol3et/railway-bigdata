'use client';
import React, { useEffect, useRef, useState } from 'react';
import type { ExecutionRow, ViewAccessibleTable } from '../generated/contracts';
import type { ViewRendererProps } from '../generated/view-module';
import { Value } from './Value';
import { markFor, selectionFor } from './selection';
import { themeTokens } from './theme';
import * as adapter from './adapter/vega';

function fieldOf(layer: ViewRendererProps['ir']['layers'][number]) {
  const text = layer.encoding.text;
  return text && 'field' in text ? text.field : null;
}
function cellOf(props: ViewRendererProps, row: ExecutionRow, field: string) {
  const index = row.values['_vw_cell_' + field];
  return typeof index === 'number' ? props.cells[index] : undefined;
}
function open(props: ViewRendererProps, row: ExecutionRow, layerId: string, field: string | null,
  kind: 'point' | 'row' | 'cell' = 'cell') {
  props.onSelect(selectionFor(row, kind, field));
  props.onOpenMark(markFor(row, layerId, field));
}
function SourceButton({props, row, field, layerId = 'main', kind = field === null ? 'row' : 'cell'}: {
  props: ViewRendererProps; row: ExecutionRow; field: string | null; layerId?: string; kind?: 'point' | 'row' | 'cell';
}) {
  return <button type="button" className="vw-source" aria-label={`Source for ${row.values._vw_label || row.values._vw_subject || row.row_id}${field ? ', ' + field : ''}`}
    onClick={() => open(props, row, layerId, field, kind)}>Source <span aria-hidden="true">↗</span></button>;
}
function Notes({props}: {props: ViewRendererProps}) {
  return <>{props.tables.annotations.filter(r => r.values._vw_kind !== 'reference_line').map(row =>
    <p className="vw-note" key={row.row_id} data-kind={row.values._vw_kind}>{String(row.values._vw_text ?? '')}</p>)}</>;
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
      {cellOf(props, props.tables.main[0], field)?.unit_label && <small className="vw-unit-heading">{cellOf(props, props.tables.main[0], field)!.unit_label}</small>}
    </th>)}<th scope="col">Evidence</th></tr></thead>
      <tbody>{props.tables.main.map(row => <tr key={row.row_id} data-row-id={row.row_id}>
        {fields.map(({field, layer}) => {
          const cell = cellOf(props, row, field);
          const content = cell ? <Value cell={cell}/> : String(row.values[field] ?? '—');
          return <td key={field} className={cell ? 'vw-numeric' : ''}>
            {layer.mark === 'quote' ? <blockquote>{content}</blockquote> : content}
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
  return <div className="vw-key vw-view">
    <p className="vw-eyebrow">{String(row.values._vw_label ?? '')}</p>
    <div className={`vw-key-value ${cell.value === null ? 'vw-key-missing' : ''}`}><Value cell={cell}/></div>
    <p className="vw-unit">{cell.unit_label}</p>
    <SourceButton props={props} row={row} field={field} kind="point"/><Notes props={props}/>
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
    {subjects.map(subject => <section key={subject} aria-label={subject}>
      <h3>{subject}</h3><div className="vw-role-grid">
        {roles.map(role => {
          const row = props.tables.main.find(r => r.values._vw_subject === subject && r.values.statement_role === role);
          const cell = row && textField ? cellOf(props, row, textField) : undefined;
          return <article className="vw-role" key={role}><h4>{roleLabels[role]}</h4>
            {row ? <><div className="vw-statement">{cell ? <><Value cell={cell}/><p className="vw-unit">{cell.unit_label}</p></> : <blockquote>{String(row.values[textField ?? 'statement'] ?? 'Statement unavailable')}</blockquote>}</div>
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
      <span><strong>{String(row.values._vw_series)} </strong>
        {group.map(item => String(item.values._vw_x)).join(', ')} — {cell ? <Value cell={cell}/> : String(row.values._vw_description ?? '')}</span>
    </li>;
  })}</ul>;
}

export function ChartView(props: ViewRendererProps) {
  const element = useRef<HTMLDivElement>(null), current = useRef(props);
  const handle = useRef<adapter.ChartHandle | null>(null);
  const [error, setError] = useState(''), [ready, setReady] = useState(false);
  current.current = props;
  useEffect(() => {
    const container = element.current;
    if (!container || !props.tables.main.length) return;
    let cancelled = false, instance: adapter.ChartHandle | undefined;
    setReady(false); setError('');
    const size = {width: Math.max(160, Math.floor(container.clientWidth || props.size.width)), height: Math.max(160, Math.floor(props.size.height))};
    void adapter.render(props.ir, props.tables, {...themeTokens(container), ...props.tokens}, container, size).then(result => {
      instance = result;
      if (cancelled) {adapter.dispose(result); return;}
      handle.current = result;
      adapter.on(result, 'open', ({row, layerId, column}) => open(current.current, row, layerId, column, 'point'));
      adapter.highlight(result, current.current.highlight);
      setReady(true);
    }).catch(e => {if (!cancelled) setError(e instanceof Error ? e.message : 'Chart unavailable');});
    return () => {cancelled = true; if (instance) adapter.dispose(instance); handle.current = null;};
  }, [props.ir, props.tables, props.size.width, props.size.height, props.tokens]);
  useEffect(() => {if (handle.current) adapter.highlight(handle.current, props.highlight);}, [props.highlight]);
  if (!props.tables.main.length) return <Empty/>;
  return <div className="vw-view vw-chart-view" data-error={error || undefined}>
    {error && <><Failure message="This view is not available in this build. The exact table is shown below."/><TableView {...props}/></>}
    <div className="vw-chart" ref={element} data-ready={ready} hidden={!!error} aria-label="Chart"/>
    <GapNotes {...props}/><Notes props={props}/>
    <details className="vw-data"><summary>Values and sources</summary>
      <div className="vw-table-scroll"><table className="vw-table"><thead><tr><th>Series / period</th><th>Value</th><th>Evidence</th></tr></thead>
        <tbody>{props.tables.main.map(row => {const field = String(row.values._vw_column ?? ''); const cell = cellOf(props, row, field);
          return <tr key={row.row_id}><th scope="row">{String(row.values._vw_label)}</th><td>{cell && <Value cell={cell}/>}</td>
            <td><SourceButton props={props} row={row} field={field}/></td></tr>;})}</tbody></table></div>
    </details>
  </div>;
}

export function Empty() {return <div className="vw-state" role="status"><span aria-hidden="true">∅</span><strong>No rows to show</strong><p>This result contains no values or statements.</p></div>;}
export function Failure({message}: {message: string}) {return <div className="vw-state vw-error" role="alert"><span aria-hidden="true">!</span><strong>View unavailable</strong><p>{message}</p></div>;}
export function Skeleton() {return <div className="vw-state vw-skeleton" role="status"><strong>Preparing view…</strong><p>The saved result will appear here.</p></div>;}

export function describe(tables: ViewRendererProps['tables']): {summary: string; table: ViewAccessibleTable} {
  const headers = Object.keys(tables.main[0]?.values ?? {}).filter(k => !k.startsWith('_vw_'));
  const summary = tables.annotations.filter(row => row.values._vw_kind === 'summary').map(row => String(row.values._vw_text)).join(' ');
  const rows = tables.main.map(row => headers.map(field => {
    const c = row.cells[field];
    return c ? c.value ?? c.missing_detail ?? String(c.missing_reason).replaceAll('_', ' ') : String(row.values[field] ?? '—');
  }));
  return {summary: summary || (tables.main.length ? 'Stored values and statements, with source details for each row.' : 'No rows to show.'), table: {headers, rows}};
}
