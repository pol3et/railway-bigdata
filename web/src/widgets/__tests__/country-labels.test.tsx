import assert from 'node:assert/strict';
import { test } from 'node:test';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { JSDOM } from 'jsdom';
import fixture from '../../../../tests/fixtures/VW/line.json';
import type { ViewRendererProps } from '../../generated/view-module';
import { ChartView, TableView, describe } from '../views';
import { placeLabel } from '../format';
import { specification } from '../adapter/vega';

function props(): ViewRendererProps {
  const packet = structuredClone(fixture);
  packet.view.ir.scales.color.domain = ['AT', 'HU', 'XX'];
  for (const [i, row] of packet.render_tables.main.entries()) {
    const geo = ['AT', 'HU', 'XX'][i % 3];
    Object.assign(row.values, { geo, _vw_series: geo, _vw_label: `${geo} · ${row.values._vw_x}` });
  }
  return { ir: packet.view.ir, tables: packet.render_tables, cells: packet.cells,
    size: { width: 500, height: 300 }, tokens: {}, highlight: [], onSelect() {}, onOpenMark() {} } as unknown as ViewRendererProps;
}

test('country helper expands known series and keeps unknown codes', () => {
  assert.equal(placeLabel('AT'), 'Austria');
  assert.equal(placeLabel('HU · 2004'), 'Hungary · 2004');
  assert.equal(placeLabel('XX · 2004'), 'XX · 2004');
  assert.equal(placeLabel('toString'), 'toString');
  assert.equal(placeLabel('__proto__ · 2004'), '__proto__ · 2004');
});

test('chart legends, tooltip labels and country axes use names without changing stored rows', () => {
  const p = props(), before = JSON.stringify(p);
  const spec = specification(p.ir, p.tables, p.tokens, p.size);
  const layer = spec.layer.find((l: any) => l.mark.type === 'point');
  assert.deepEqual(layer.encoding.color.scale.domain, ['Austria', 'Hungary', 'XX']);
  assert.equal(layer.data.values[0]._vw_series, 'Austria');
  assert.equal(layer.data.values[0]._vw_label, 'Austria · 2010');
  assert.equal(layer.data.values[0]._vw_source_row, p.tables.main[0]);
  assert.equal(JSON.stringify(p), before);
  const ranked = props();
  ranked.ir.scales.x!.domain = ['HU', 'AT', 'XX'];
  for (const row of ranked.tables.main) row.values._vw_x = row.values._vw_series;
  const ranking = specification(ranked.ir, ranked.tables, ranked.tokens, ranked.size);
  const point = ranking.layer.find((l: any) => l.mark.type === 'point');
  assert.deepEqual(point.encoding.x.scale.domain, ['Hungary', 'Austria', 'XX']);
  assert.equal(point.data.values[0]._vw_x, 'Austria');
});

test('values and sources, table fallback, accessible rows and source buttons use names', () => {
  const p = props();
  const chart = new JSDOM(renderToStaticMarkup(<ChartView {...p}/>)).window.document;
  assert.equal(chart.querySelector('tbody th')!.textContent, 'Austria · 2010');
  assert.match(chart.querySelector('.vw-source')!.getAttribute('aria-label')!, /Austria/);
  const table = new JSDOM(renderToStaticMarkup(<TableView {...p}/>)).window.document;
  assert.equal(table.querySelector('tbody td')!.textContent, 'Austria');
  assert.ok(describe(p.tables).table.rows.some(row => row.includes('Hungary')));
  assert.ok(describe(p.tables).table.rows.some(row => row.includes('XX')));
});
