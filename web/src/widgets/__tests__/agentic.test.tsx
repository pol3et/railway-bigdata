import assert from 'node:assert/strict';
import {test} from 'node:test';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import type {ViewRendererProps} from '../../generated/view-module';
import type {ViewIR} from '../../generated/contracts';
import fixture from '../../../../tests/fixtures/VW/line.json';
import {specification} from '../adapter/vega';
import {TableView, ChartView} from '../views';

export function focusFixture(): ViewRendererProps {
  const ir = structuredClone(fixture.view.ir) as ViewIR;
  const tables = structuredClone(fixture.render_tables) as ViewRendererProps['tables'];
  ir.layers = ir.layers.filter(layer => layer.mark !== 'line');
  ir.layers.find(layer => layer.mark === 'point')!.mark = 'bar';
  const rows = tables.main.slice(0, 3);
  rows[0].values._vw_highlight = 'selected';
  rows[1].values._vw_highlight = 'other';
  rows[2].values._vw_highlight = 'selected';
  // Supplied focus has its own color map; it must not become a series palette.
  for (const layer of ir.layers) if (layer.mark === 'bar') layer.encoding.color = {
    field: '_vw_highlight', type: 'nominal', unit: null, format: null,
    map: {selected: 'token:accent', other: 'token:missing'},
  };
  return {ir, tables: {...tables, main: rows}, cells: fixture.cells as ViewRendererProps['cells'],
    size: {width: 420, height: 260}, tokens: {}, highlight: [], onSelect: () => {}, onOpenMark: () => {}};
}

test('explicit country color maps follow display labels while stored keys stay raw', () => {
  const props = focusFixture();
  const bar = props.ir.layers.find(layer => layer.mark === 'bar')!;
  bar.encoding.color = {field: '_vw_series', type: 'nominal', unit: null, format: null, map: {AT: '#123456', HU: '#654321'}};
  props.tables.main[0].values._vw_series = 'AT';
  props.tables.main[1].values._vw_series = 'HU';
  const spec = specification(props.ir, props.tables, {}, props.size);
  const rendered = spec.layer.find((layer: any) => layer.mark.type === 'bar');
  assert.deepEqual(rendered.encoding.color.scale, {domain: ['Austria', 'Hungary'], range: ['#123456', '#654321']});
  assert.equal(props.tables.main[0].values._vw_series, 'AT');
});

for (const theme of ['light', 'dark']) {
  test(`VW01/${theme}: focus bar uses supplied colors and outline without changing values or gaps`, async () => {
    const props = focusFixture();
    const {compile} = await import('vega-lite');
    const {parse, View} = await import('vega');
    const before = JSON.stringify(props.tables);
    const tokens = {accent: theme === 'dark' ? '#91b5ff' : '#2a5bd7', ink: theme === 'dark' ? '#eeeeee' : '#111111'};
    const spec = specification(props.ir, props.tables, tokens, props.size);
    const bar = spec.layer.find((layer: any) => layer.mark.type === 'bar');
    assert.deepEqual(bar.encoding.color.scale, {domain: ['selected', 'other'], range: [tokens.accent, '#c3c2b7']});
    const view = new View(parse(compile(spec as never).spec), {renderer: 'none'});
    try {
      await view.runAsync();
      const svg = await view.toSVG();
      assert.match(svg, /stroke-width="3"/);
      assert.equal(JSON.stringify(props.tables), before, 'rendering must not rewrite order, decimals or missingness');
    } finally {view.finalize();}
  });

  test(`VW01/${theme}: table and Values and sources mark only supplied focus rows and retain missing reasons`, () => {
    const props = focusFixture();
    props.cells = structuredClone(props.cells);
    props.cells[0] = {...props.cells[0], value: '100.000000000001', display: '100.000000000001'};
    props.tables.main[0].values.value = '100.000000000001';
    props.tables.main[0].values._vw_y = '100.000000000001';
    props.tables.main[0].values._vw_display = '100.000000000001';
    props.cells[1] = {...props.cells[1], value: null, status: null, missing_reason: 'not_observed', missing_detail: 'Endpoint not published', display: 'Not reported'};
    Object.assign(props.tables.main[1].values, {value: null, _vw_y: null, _vw_status: null, _vw_missing: 'not_observed', _vw_description: 'Endpoint not published', _vw_display: 'Not reported'});
    props.tables.gaps = [props.tables.main[1]];
    const before = JSON.stringify(props.tables);
    for (const Component of [TableView, ChartView]) {
      const html = renderToStaticMarkup(<div data-theme={theme}><Component {...props}/></div>);
      assert.equal((html.match(/data-focus="true"/g) ?? []).length, 2);
      assert.equal((html.match(/Focus country/g) ?? []).length, 2);
      assert.match(html, /Source for/);
      assert.ok(html.includes('100.000000000001'));
      assert.ok(html.includes('Not reported')); assert.ok(html.includes('Endpoint not published'));
      const rows = html.slice(html.indexOf('<tbody>'), html.indexOf('</tbody>'));
      assert.ok(rows.indexOf('2010') < rows.indexOf('2011') && rows.indexOf('2011') < rows.indexOf('2012'));
      assert.equal(JSON.stringify(props.tables), before);
    }
  });
}
