// Display-only wording helpers: units in words, rounded percentages that keep the exact text.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { presetLabel, roundPercents, sentenceCase, unitCodeFor, unitLabel, unitTitle } from '../format';
import { specification } from '../adapter/vega';
import fixture from '../../../../tests/fixtures/VW/line.json';
import type { ViewIR } from '../../generated/contracts';

test('unit codes read as words and keep the code as secondary text', () => {
  assert.equal(unitLabel('THS_T'), 'thousand tonnes');
  assert.equal(unitTitle('THS_T'), 'thousand tonnes (THS_T)');
  assert.equal(unitTitle('MIO_PKM'), 'million passenger-km (MIO_PKM)');
  assert.equal(unitLabel('million passenger-km'), 'million passenger-km', 'unknown text is shown unchanged');
  assert.equal(unitLabel(null), '');
  assert.equal(presetLabel('line'), 'Line chart');
  assert.equal(presetLabel('source_comparison'), 'Source comparison');
  assert.equal(sentenceCase('period'), 'Period');
});

test('long percentages round to one decimal for display only, exact text retained', () => {
  const text = 'AT: 2004 92930; 2025 96162. 22 of 22 observed. Change: 3232 (3.477886581298%).';
  const pieces = roundPercents(text);
  assert.equal(pieces.map(p => p.text).join(''), 'AT: 2004 92930; 2025 96162. 22 of 22 observed. Change: 3232 (3.5%).');
  assert.deepEqual(pieces.filter(p => p.exact).map(p => p.exact), ['3.477886581298%']);
  assert.equal(roundPercents('-0.04%').map(p => p.text).join(''), '0.0%', 'no negative zero');
  assert.equal(roundPercents('9.96%').map(p => p.text).join(''), '10.0%', 'carries into the whole part');
  assert.equal(roundPercents('-12.25%').map(p => p.text).join(''), '-12.3%', 'half away from zero');
  assert.equal(roundPercents('12.5% and 7%').length, 1, 'short values are left exactly as written');
});

test('chart axis titles use unit words with the code, and field names in sentence case', () => {
  const ir = structuredClone((fixture as unknown as { view: { ir: ViewIR } }).view.ir);
  ir.axes = { ...ir.axes, y: { ...ir.axes.y, title: 'THS_T' }, x: { ...ir.axes.x, title: 'period' } };
  const spec = specification(ir, (fixture as any).render_tables, {}, { width: 400, height: 200 });
  const layer = spec.layer.find((l: any) => l.encoding?.y?.axis);
  assert.equal(layer.encoding.y.axis.title, 'thousand tonnes', 'the code moves to a tooltip on the drawn title');
  assert.equal(unitCodeFor('thousand tonnes'), 'THS_T');
  assert.equal(unitCodeFor('Period'), undefined);
  assert.equal(layer.encoding.x.axis.title, 'Period');
});
