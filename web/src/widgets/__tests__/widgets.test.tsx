import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync, readdirSync } from 'node:fs';
import { resolve } from 'node:path';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import type { ViewRendererProps } from '../../generated/view-module';
import type { CellView, ViewIR } from '../../generated/contracts';
import fixture from '../../../../tests/fixtures/VW/line.json';

const root = resolve(import.meta.dirname, '../../../..');
const props = fixture as unknown as { view: { ir: ViewIR }; render_tables: ViewRendererProps['tables']; cells: CellView[]; render_hash: string };
const base: ViewRendererProps = {ir: props.view.ir, tables: props.render_tables, cells: props.cells,
  size: {width: 360, height: 260}, tokens: {}, highlight: [], onSelect: () => {}, onOpenMark: () => {}};

test('test_five_presets_registered and canonical ViewModule interface', async () => {
  const { registry } = await import('../registry');
  assert.deepEqual(Object.keys(registry), ['key_number', 'line', 'bar', 'table', 'source_comparison']);
  for (const module of Object.values(registry)) {
    assert.equal(module.irVersion, 1);
    assert.ok(module.describe(props.render_tables).summary);
    assert.ok(module.Skeleton({size: {cols: 4, rows: 3}}));
  }
});

test('test_selection_pins_version_and_render_hash', async () => {
  const { selectionFor } = await import('../selection');
  const row = props.render_tables.main[1];
  const selected = selectionFor(row, 'point', 'value');
  assert.equal(selected.widget_id, '00000000-0000-4000-8000-000000000031');
  assert.equal(selected.version, 3);
  assert.equal(selected.render_hash, fixture.render_hash);
  assert.deepEqual(selected.row_ids, ['r1']);
  assert.equal(selected.column, 'value');
  assert.throws(() => selectionFor({...row, values: {}}, 'point', 'value'));
});

test('test_all_closed_markers_have_encoding', async () => {
  const { markers } = await import('../markers');
  const schema = JSON.parse(readFileSync(resolve(root, 'contracts/schema/value.schema.json'), 'utf8'));
  const terms = ['ValueStatus', 'MissingReason', 'CellFlag'].flatMap(name => schema.$defs[name].enum);
  assert.deepEqual(Object.keys(markers).sort(), terms.sort());
  assert.equal(markers.not_applicable.pattern, 'none');
  assert.equal(markers.outside_span.pattern, 'none');
});

test('test_publisher_estimate_not_chart_approximation and exact text', async () => {
  const { Value } = await import('../Value');
  const cell = {...props.cells[0], value: '9007199254740993.54', display: '9007199254740993.54', status: 'estimated_publisher'} as CellView;
  const html = renderToStaticMarkup(<Value cell={cell}/>);
  assert.ok(html.includes('9007199254740993.54'));
  assert.ok(html.includes('Publisher estimate'));
  assert.ok(!html.includes('≈'));
  const chart = renderToStaticMarkup(<Value cell={{...cell, status: 'estimated_chart_read'}}/>);
  assert.ok(chart.includes('≈') && chart.includes('chart'));
});

test('test_adapter_has_no_hidden_arithmetic', async () => {
  const { specification } = await import('../adapter/vega');
  const spec = specification(base.ir, base.tables, base.tokens, base.size);
  const visit = (value: unknown) => {
    if (value && typeof value === 'object') for (const [key, v] of Object.entries(value)) {
      assert.ok(!['transform', 'calculate', 'aggregate', 'bin', 'window', 'expr', 'url'].includes(key), key);
      if (key === 'stack') assert.equal(v, null);
      visit(v);
    }
  };
  visit(spec);
  assert.equal(JSON.stringify(props.render_tables), JSON.stringify(fixture.render_tables));
  const source = readFileSync(resolve(root, 'web/src/widgets/adapter/vega.ts'), 'utf8');
  assert.ok(!/parseFloat|parseInt|\.reduce\(/.test(source));
  for (const filename of readdirSync(resolve(root, 'web/src/widgets')).filter(f => /\.tsx?$/.test(f))) {
    const code = readFileSync(resolve(root, 'web/src/widgets', filename), 'utf8');
    assert.ok(!/from ['"]vega/.test(code), filename);
  }
});

test('adapter rejects unsupported marks; does not silently ignore them', async () => {
  const { specification } = await import('../adapter/vega');
  const bad = structuredClone(base.ir);
  bad.layers[0].mark = 'arc';
  assert.throws(() => specification(bad, base.tables, {}, base.size), /UNSUPPORTED_MARK/);
});

test('grouped bars and missing slots share one series offset domain', async () => {
  const {specification} = await import('../adapter/vega');
  const ir = structuredClone(base.ir);
  ir.layers = ir.layers.filter(layer => layer.mark !== 'line');
  ir.layers.find(layer => layer.mark === 'point')!.mark = 'bar';
  ir.scales.color!.domain = ['Austria', 'Hungary'];
  const spec = specification(ir, base.tables, {}, base.size);
  const gap = spec.layer.find((layer: any) => layer.mark.type === 'rect');
  const bar = spec.layer.find((layer: any) => layer.mark.type === 'bar');
  assert.deepEqual(gap.encoding.xOffset, {field: '_vw_series', scale: {domain: ['Austria', 'Hungary']}});
  assert.deepEqual(gap.encoding.xOffset, bar.encoding.xOffset);
});

test('country ranking bars occupy the full category slot in supplied rank order', async () => {
  const {specification} = await import('../adapter/vega');
  const ir = structuredClone(base.ir);
  const tables = structuredClone(base.tables);
  ir.layers = ir.layers.filter(layer => layer.mark !== 'line');
  ir.layers.find(layer => layer.mark === 'point')!.mark = 'bar';
  ir.scales.x!.domain = ['Hungary', 'Austria'];
  ir.scales.color!.domain = ['Austria', 'Hungary'];
  for (const rows of Object.values(tables)) for (const row of rows) row.values._vw_x = row.values._vw_series;
  const spec = specification(ir, tables, {}, base.size);
  const bar = spec.layer.find((layer: any) => layer.mark.type === 'bar');
  assert.deepEqual(bar.encoding.x.scale.domain, ['Hungary', 'Austria']);
  assert.equal(bar.encoding.xOffset, undefined);
  assert.equal(spec.layer.find((layer: any) => layer.mark.type === 'rect').encoding.xOffset, undefined);
});

test('test_keyboard_source_button is a native button with a pinned cell', async () => {
  const { TableView } = await import('../views');
  const ir = structuredClone(base.ir);
  ir.layers = [{...ir.layers[0], id: 'value', mark: 'cell', data: 'main',
    encoding: {...ir.layers[0].encoding, text: {field: 'value', type: 'quantitative', unit: null, format: null, map: null}}}];
  const html = renderToStaticMarkup(<TableView {...base} ir={ir}/>);
  assert.match(html, /<button[^>]*aria-label="Source for/);
  assert.ok(html.includes('100'));
});

test('test_base_control_one_commit_no_model and no speculative value', async () => {
  const { JSDOM } = await import('jsdom');
  const dom = new JSDOM('<div id="root"></div>', {url: 'http://localhost'});
  const saved = Object.getOwnPropertyDescriptors(globalThis);
  Object.assign(globalThis, {window: dom.window, document: dom.window.document, HTMLElement: dom.window.HTMLElement,
    IS_REACT_ACT_ENVIRONMENT: true});
  const {createRoot} = await import('react-dom/client');
  const {act} = await import('react');
  const {Controls} = await import('../Controls');
  const root = createRoot(dom.window.document.getElementById('root')!);
  const calls: unknown[] = [];
  let finish!: () => void;
  try {
    await act(async () => { root.render(<Controls widgetId="w" version={3} preset="line" allowedPresets={['line', 'table']}
      basePeriod="2010" basePeriods={['2010', '2011', '2012']} onEdit={async action => {
        calls.push(action); await new Promise<void>(r => {finish = r;});
      }}/>); });
    const select = dom.window.document.querySelector<HTMLSelectElement>('[aria-label="Base period"]')!;
    await act(async () => {select.value = '2011'; select.dispatchEvent(new dom.window.Event('change', {bubbles: true}));});
    assert.equal(calls.length, 0);
    assert.equal(select.value, '2011');
    const button = (label:string) => [...dom.window.document.querySelectorAll('button')].find(b=>b.textContent===label)!;
    await act(async()=>button('Discard').click());
    assert.equal(calls.length, 0);
    assert.equal(select.value, '2010');
    await act(async()=>{select.value='2011';select.dispatchEvent(new dom.window.Event('change',{bubbles:true}));});
    await act(async()=>button('Apply').click());
    assert.equal(calls.length, 1);
    assert.deepEqual(calls[0], {widget_id: 'w', base_version: 3, kind: 'base_period', preset: null, base_period: '2011'});
    assert.ok(select.disabled);
    assert.equal(select.value, '2011'); // Draft only; the committed prop remains 2010.
    await act(async () => finish());
    assert.equal(select.value, '2010');
  } finally {
    await act(async () => root.unmount()); dom.window.close();
    for (const key of ['window','document','HTMLElement','IS_REACT_ACT_ENVIRONMENT']) {
      if (saved[key]) Object.defineProperty(globalThis, key, saved[key]); else Reflect.deleteProperty(globalThis, key);
    }
  }
});

test('every missing cell has the shared reason marker, including quote/table fallback', async () => {
  const {Value} = await import('../Value');
  const html = renderToStaticMarkup(<Value cell={{...props.cells[0], value: null, status: null,
    display: 'Not reported', missing_reason: 'not_observed'}}/>);
  assert.match(html, /data-pattern="hatch"/);
});

test('highlight discards other widget versions', async () => {
  const {JSDOM} = await import('jsdom');
  const {highlight} = await import('../adapter/vega');
  const dom = new JSDOM('<svg><path data-row-id="r1" data-widget-id="w1" data-version="3" data-layer-id="main" data-column="value"/></svg>');
  const container = dom.window.document.body;
  const fake = {container} as Parameters<typeof highlight>[0];
  highlight(fake, [{widget_id: 'w1', version: 2, row_id: 'r1', layer_id: 'main', column: 'value'}]);
  assert.equal(container.querySelector('path')?.getAttribute('aria-pressed'), 'false');
  highlight(fake, [{widget_id: 'w1', version: 3, row_id: 'r1', layer_id: 'main', column: 'value'}]);
  assert.equal(container.querySelector('path')?.getAttribute('aria-pressed'), 'true');
  dom.window.close();
});
