import assert from 'node:assert/strict';
import { test } from 'node:test';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { TableView, describe } from '../views';
import fixture from '../../../../tests/fixtures/VW/line.json';
import type { ViewRendererProps } from '../../generated/view-module';

const summary = {
  _vw_kind: 'summary', _vw_text: 'Legacy debug text must not be used.',
  _vw_series_label: 'Austria', _vw_first_period: '2004', _vw_last_period: '2025',
  _vw_first_value: '92930', _vw_last_value: '96162', _vw_difference: '3232',
  _vw_percent_change: '3.477886581298', _vw_observed: 22, _vw_expected: 22,
  _vw_unit_code: 'THS_T', _vw_unit_label: 'thousand tonnes', _vw_frequency: 'A',
  _vw_first_missing_label: null, _vw_last_missing_label: null, _vw_change_unavailable: null,
};
function render(values: Record<string, string | number | null>) {
  const tables = structuredClone(fixture.render_tables) as ViewRendererProps['tables'];
  tables.annotations = [{ row_id: 'summary-0', values, cells: {}, evidence_ids: [] }];
  const props = { ir: fixture.view.ir, tables, cells: fixture.cells, onSelect: () => {}, onOpenMark: () => {} } as unknown as ViewRendererProps;
  return { text: describe(tables).summary, markup: renderToStaticMarkup(<TableView {...props}/>) };
}

test('visible notes and accessible description use structured summary fields', () => {
  const { text, markup } = render(summary);
  const expected = 'Austria: From 92,930 thousand tonnes in 2004 to 96,162 in 2025: +3,232 (+3.5%). All 22 years observed.';
  assert.equal(text, expected);
  assert.ok(markup.includes(expected));
  assert.ok(!markup.includes('Legacy debug'));
});

test('gaps, negative changes, exact large decimals and missing change remain honest', () => {
  assert.match(render({ ...summary, _vw_observed: 21 }).text, /21 of 22 years observed; 1 missing\./);
  assert.match(render({ ...summary, _vw_difference: '-1234.50', _vw_percent_change: '-12.25' }).text, /-1,234.50 \(-12.3%\)/);
  assert.match(render({ ...summary, _vw_first_value: '9007199254740993.125' }).text, /9,007,199,254,740,993.125/);
  assert.match(render({ ...summary, _vw_difference: '0', _vw_percent_change: '0' }).text, /\+0 \(\+0.0%\)/);
  assert.match(render({ ...summary, _vw_percent_change: null }).text, /percentage unavailable/);
  assert.match(render({ ...summary, _vw_first_value: null, _vw_first_missing_label: 'Not observed',
    _vw_difference: null, _vw_percent_change: null, _vw_change_unavailable: 'Requested endpoint is absent.' }).text,
    /Not observed.*Change unavailable: Requested endpoint is absent\./);
});

test('single point and nonannual coverage do not imply a measured change or years', () => {
  const { text } = render({ ...summary, _vw_first_period: '2025', _vw_first_value: '96162',
    _vw_difference: null, _vw_percent_change: null, _vw_observed: 1, _vw_expected: 1 });
  assert.equal(text, 'Austria: 96,162 thousand tonnes in 2025. Only one year observed; change unavailable.');
  assert.match(render({ ...summary, _vw_frequency: 'Q' }).text, /All 22 quarters observed\./);
});

test('saved text-only annotations retain their fallback', () => {
  assert.equal(render({ _vw_kind: 'summary', _vw_text: 'Saved summary.' }).text, 'Saved summary.');
});
