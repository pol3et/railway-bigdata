import React from 'react';
import type { CellView } from '../generated/contracts';
import { markers, statusText } from './markers';
import { groupDigits, unitLabel } from './format';

export function Value({cell}: {cell: CellView}) {
  const term = cell.status ?? cell.missing_reason!;
  const marker = markers[term];
  return <span className={`vw-value vw-${term} ${cell.cell_flags.includes('partial') ? 'vw-partial' : ''}`}
    data-term={term} title={statusText(cell)} data-exact={cell.value === null ? undefined : cell.display}>
    {cell.value === null && marker.pattern !== 'none' && <span className="vw-gap-swatch" data-pattern={marker.pattern} aria-hidden="true"/>}
    {cell.status === 'estimated_chart_read' && <span aria-label="Chart read">≈ </span>}
    <span className="vw-value-text">{cell.value === null ?
      (term === 'not_applicable' ? 'n/a' : term === 'outside_span' ? '—' : cell.display) : groupDigits(cell.display)}</span>
    {cell.value !== null && cell.status !== 'observed' && cell.status !== 'estimated_chart_read' &&
      <sup className="vw-symbol" aria-label={marker.label}>{marker.symbol}</sup>}
    {cell.status === 'estimated_chart_read' && <small className="vw-badge">chart</small>}
    {cell.cell_flags.filter(f => f !== 'partial').map(flag =>
      <sup className="vw-symbol" key={flag} aria-label={markers[flag].label}>{markers[flag].symbol}</sup>)}
    {cell.value === null && marker.symbol && !['not_applicable', 'outside_span'].includes(term) &&
      <span className="vw-symbol" aria-hidden="true"> {marker.symbol}</span>}
    {cell.coverage && <small className="vw-coverage">{cell.coverage.observed} of {cell.coverage.expected} reported</small>}
    {cell.uncertainty && <small className="vw-coverage">±{cell.uncertainty.abs} {unitLabel(cell.unit_label)}</small>}
  </span>;
}
