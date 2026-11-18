// Chart and values-list behaviour during live tile resizes. Synthetic fixtures only.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { JSDOM } from 'jsdom';
import type { ViewRendererProps } from '../../generated/view-module';
import type { CellView, ViewIR } from '../../generated/contracts';
import fixture from '../../../../tests/fixtures/VW/line.json';

const packet = fixture as unknown as { view: { ir: ViewIR }; render_tables: ViewRendererProps['tables']; cells: CellView[] };

function browser() {
  const dom = new JSDOM('<div id="root"></div>', { url: 'https://example.org', pretendToBeVisual: true });
  const observers: { callback: () => void; targets: Element[] }[] = [];
  class ResizeObserver {
    entry: { callback: () => void; targets: Element[] };
    constructor(callback: () => void) { this.entry = { callback, targets: [] }; observers.push(this.entry); }
    observe(target: Element) { this.entry.targets.push(target); }
    unobserve() {}
    disconnect() { this.entry.targets = []; }
  }
  Object.assign(globalThis, { window: dom.window, document: dom.window.document,
    HTMLElement: dom.window.HTMLElement, SVGElement: dom.window.SVGElement, Element: dom.window.Element, Node: dom.window.Node,
    ResizeObserver, requestAnimationFrame: dom.window.requestAnimationFrame.bind(dom.window),
    cancelAnimationFrame: dom.window.cancelAnimationFrame.bind(dom.window), IS_REACT_ACT_ENVIRONMENT: true });
  const frame = () => new Promise(resolve => dom.window.requestAnimationFrame(() => resolve(undefined)));
  const notify = (target: Element) => observers.filter(o => o.targets.includes(target)).forEach(o => o.callback());
  return { dom, frame, notify };
}
const settle = async (frame: () => Promise<unknown>, n = 6) => { for (let i = 0; i < n; i++) await act(async () => { await frame(); }); };

test('chart_is_resized_in_place_not_rebuilt_when_the_tile_size_changes', async () => {
  const { dom, frame, notify } = browser();
  const { ChartView } = await import('../views');
  const root = createRoot(document.getElementById('root')!);
  const props: ViewRendererProps = { ir: packet.view.ir, tables: packet.render_tables, cells: packet.cells,
    size: { width: 360, height: 220 }, tokens: {}, highlight: [], onSelect() {}, onOpenMark() {} };
  await act(async () => root.render(<ChartView {...props} />));
  await settle(frame);
  const chart = document.querySelector('.vw-chart')!;
  assert.equal(chart.getAttribute('data-ready'), 'true', 'the first view is built');
  const first = chart.querySelector('svg');
  assert.ok(first, 'an SVG view is mounted');
  const added: Node[] = [];
  new dom.window.MutationObserver(list => list.forEach(m => added.push(...m.addedNodes))).observe(chart, { childList: true });
  // A burst of size changes inside one frame, as a drag or resize produces.
  for (const width of [380, 400, 420, 440, 460, 480]) {
    await act(async () => root.render(<ChartView {...props} size={{ width, height: 240 }} />));
    notify(chart);
  }
  await settle(frame);
  assert.equal(added.length, 0, 'no new view is mounted for a size change');
  assert.equal(chart.querySelectorAll('svg').length, 1);
  assert.equal(chart.querySelector('svg'), first, 'the same live view is kept');
  assert.equal(chart.querySelector('svg')!.getAttribute('width'), '480', 'the live view takes the latest size');
  assert.equal(chart.querySelectorAll('defs[data-vw-decor]').length, 1, 'decorations are re-applied, not duplicated');
  // New data still builds a new view.
  await act(async () => root.render(<ChartView {...props} tables={structuredClone(packet.render_tables)} size={{ width: 480, height: 240 }} />));
  await settle(frame);
  assert.ok(added.length > 0, 'changed data re-embeds the chart');
  assert.equal(chart.querySelectorAll('svg').length, 1);
  await act(async () => root.unmount());
  dom.window.close();
});

test('values_and_sources_opens_on_request_and_shows_the_scroll_hint_only_on_overflow', async () => {
  const { dom, frame, notify } = browser();
  const { ChartView } = await import('../views');
  let scrollHeight = 100;
  Object.defineProperty(dom.window.HTMLElement.prototype, 'scrollHeight', { configurable: true, get() { return this.classList.contains('vw-table-scroll') ? scrollHeight : 0; } });
  Object.defineProperty(dom.window.HTMLElement.prototype, 'clientHeight', { configurable: true, get() { return this.classList.contains('vw-table-scroll') ? 100 : 0; } });
  const root = createRoot(document.getElementById('root')!);
  const props: ViewRendererProps = { ir: packet.view.ir, tables: packet.render_tables, cells: packet.cells,
    size: { width: 360, height: 220 }, tokens: {}, highlight: [], onSelect() {}, onOpenMark() {} };
  await act(async () => root.render(<ChartView {...props} />));
  await settle(frame, 2);
  const section = document.querySelector('.vw-data')!;
  const toggle = section.querySelector<HTMLButtonElement>('.vw-data-toggle')!;
  const rows = props.tables.main.length;
  assert.equal(toggle.getAttribute('aria-expanded'), 'false', 'collapsed by default');
  await act(async()=>toggle.click());
  assert.equal(toggle.getAttribute('aria-expanded'), 'true');
  assert.match(toggle.textContent!, new RegExp(`${rows} values?`));
  assert.equal(section.querySelectorAll('tbody tr').length, rows);
  assert.equal(section.getAttribute('data-scroll'), 'none');
  assert.ok(!section.querySelector('.vw-scroll-hint'), 'no hint when every row fits');
  scrollHeight = 400;
  const scroller = section.querySelector('.vw-table-scroll')!;
  notify(scroller);
  await settle(frame, 2);
  assert.equal(section.getAttribute('data-scroll'), 'start');
  assert.match(section.querySelector('.vw-scroll-hint')!.textContent!, /scroll for more/);
  (scroller as HTMLElement).scrollTop = 300;
  await act(async () => { scroller.dispatchEvent(new dom.window.Event('scroll')); await frame(); });
  assert.equal(section.getAttribute('data-scroll'), 'end');
  assert.ok(!section.querySelector('.vw-scroll-hint'), 'the hint goes away at the end of the list');
  assert.ok(section.querySelector('thead th'), 'a header row labels the columns');
  await act(async () => toggle.click());
  assert.equal(toggle.getAttribute('aria-expanded'), 'false');
  assert.ok(section.querySelector('.vw-data-body')!.hasAttribute('hidden'));
  await act(async () => root.unmount());
  dom.window.close();
});

test('axis_unit_title_reads_in_words_with_the_code_as_a_tooltip', async () => {
  const { frame } = browser();
  const { ChartView } = await import('../views');
  const root = createRoot(document.getElementById('root')!);
  const props: ViewRendererProps = { ir: packet.view.ir, tables: packet.render_tables, cells: packet.cells,
    size: { width: 360, height: 220 }, tokens: {}, highlight: [], onSelect() {}, onOpenMark() {} };
  await act(async () => root.render(<ChartView {...props} />));
  await settle(frame);
  const titles = [...document.querySelectorAll('.role-axis-title text')].map(t => t.textContent);
  assert.ok(titles.includes('million passenger-km'), 'the unit title is words only');
  const tips = [...document.querySelectorAll('.role-axis-title title[data-vw-decor]')].map(t => t.textContent);
  assert.deepEqual(tips, ['Unit code: MIO_PKM'], 'one tooltip, on the unit title only');
  await act(async () => root.unmount());
});
