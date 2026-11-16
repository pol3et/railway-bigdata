// The single-number tile: grouped digits, unit and place in words, period in words, codes kept as titles,
// and plain-language undo controls that keep their two scopes.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import type { ViewRendererProps } from '../../generated/view-module';
import type { CellView, ViewIR } from '../../generated/contracts';
import { groupDigits, periodLabel, placeLabel } from '../format';
import fixture from '../../../../tests/fixtures/VW/key_number.json';

const data = fixture as unknown as { view: { ir: ViewIR }; render_tables: ViewRendererProps['tables']; cells: CellView[] };

function props(values: Record<string, string | number | boolean | null>, cell: Partial<CellView>): ViewRendererProps {
  const row = data.render_tables.main[0];
  return { ir: data.view.ir, cells: [{ ...data.cells[0], ...cell } as CellView],
    tables: { ...data.render_tables, main: [{ ...row, values: { ...row.values, ...values } }], annotations: [] },
    size: { width: 360, height: 260 }, tokens: {}, highlight: [], onSelect: () => {}, onOpenMark: () => {} };
}

test('digits group by thousands from the stored string, never through floating point', () => {
  assert.equal(groupDigits('2686'), '2,686');
  assert.equal(groupDigits('1234567.891'), '1,234,567.891');
  assert.equal(groupDigits('-98765'), '-98,765');
  assert.equal(groupDigits('100'), '100');
  assert.equal(groupDigits('12345678901234567890'), '12,345,678,901,234,567,890');
  assert.equal(groupDigits('n/a'), 'n/a', 'non-numeric text is unchanged');
  assert.equal(groupDigits('2,686'), '2,686', 'already formatted text is unchanged');
});

test('places and periods read as words; unknown text is unchanged', () => {
  assert.equal(placeLabel('AT'), 'Austria');
  assert.equal(placeLabel('EU27_2020'), 'European Union (27 countries, 2020 composition)');
  assert.equal(placeLabel('AT · reporting members'), 'Austria · reporting members');
  assert.equal(placeLabel('Atlantis'), 'Atlantis');
  assert.equal(periodLabel('2009-Q4'), 'Q4 2009');
  assert.equal(periodLabel('2009Q4'), 'Q4 2009');
  assert.equal(periodLabel('2009-03'), 'March 2009');
  assert.equal(periodLabel('2009'), '2009');
  assert.equal(periodLabel('2009-S1'), 'H1 2009');
  assert.equal(periodLabel('late 2009'), 'late 2009');
});

test('key number shows grouped value, unit and place in words, period in words, codes as titles', async () => {
  const { KeyNumberView } = await import('../views');
  const markup = renderToStaticMarkup(<KeyNumberView {...props(
    { _vw_series: 'AT', _vw_x: '2009-Q4', _vw_label: 'AT · 2009-Q4', _vw_subject: 'AT' },
    { value: '2686', display: '2686', unit_label: 'MIO_PKM' })}/>);
  assert.match(markup, />2,686</);
  assert.match(markup, /million passenger-km/);
  assert.match(markup, /title="Unit code: MIO_PKM"/);
  assert.match(markup, /Austria · Q4 2009/);
  assert.match(markup, /title="AT · 2009-Q4"/);
  assert.doesNotMatch(markup, />2686</);
});

test('undo reads in plain words, keeps both scopes, and marks ineligible scopes for hiding', async () => {
  const { UndoNotice } = await import('../UndoNotice');
  const undo = { turn: { eligible: false, code: null, dependencies: [] }, call: { eligible: true, code: null, dependencies: [] } };
  const markup = renderToStaticMarkup(<UndoNotice undo={undo as never} onUndo={async () => {}}/>);
  assert.doesNotMatch(markup, /Undo turn|Undo last call/);
  assert.match(markup, /aria-label="Undo last change"[^>]*>Undo</);
  assert.match(markup, /data-eligible="false"[^>]*>Undo answer</, "visible text is the accessible name");
  assert.match(markup, /title="[^"]+"/);
});

test('values show grouped digits and keep the exact stored text in the DOM', async () => {
  const { Value } = await import('../Value');
  const markup = renderToStaticMarkup(<Value cell={{ ...data.cells[0], value: '101829', display: '101829', unit_label: 'THS_T' } as CellView}/>);
  assert.match(markup, /data-exact="101829"/);
  assert.match(markup, />101,829</);
  const missing = renderToStaticMarkup(<Value cell={{ ...data.cells[0], value: null, display: 'not covered', status: null, missing_reason: 'not_covered' } as unknown as CellView}/>);
  assert.doesNotMatch(missing, /data-exact/, 'gaps have no exact value to keep');
});

test('key number keeps place, figure and unit together as one centred block, with Source in the foot', async () => {
  const { KeyNumberView } = await import('../views');
  const markup = renderToStaticMarkup(<KeyNumberView {...props({ _vw_series: 'AT', _vw_x: '2009-Q4' }, { value: '2686', display: '2686', unit_label: 'MIO_PKM' })}/>);
  assert.match(markup, /class="vw-key-figure"><p class="vw-eyebrow"/);
  assert.match(markup, /class="vw-key-foot"><button type="button" class="vw-source"/);
});
