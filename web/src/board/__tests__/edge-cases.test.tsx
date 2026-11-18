import React, { act } from 'react';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRoot } from 'react-dom/client';
import { renderToStaticMarkup } from 'react-dom/server';
import { JSDOM } from 'jsdom';
import { createBoardStore } from '../store';
import { Board } from '../Board';
import { Answer, summaryVerdict } from '../../conversation/cards/Answer';
import { Composer } from '../../conversation/Composer';
import { Start } from '../../conversation/Start';
import { Workspace } from '../Workspace';
import { answer, cell, part, progress, question, run, source, widget } from './fixtures';
import type { LayoutItem } from '../types';
import { historyFixture, historyWidget, wireWidget } from './history-fixture';

test('source_before_widget_is_retained_and_update_failure_keeps_last_good', () => {
  const store = createBoardStore({ reportId: 'source' });
  store.getState().applyPart(part('source', { ...source, evidenceId: 'e1', title: 'Held source' }, 'ev:e1'), 'r1');
  store.getState().applyPart(part('widget', widget(), 'w:w1:1', 2), 'r1');
  store.getState().applyPart(part('widget', widget('w1', 2, 'error'), 'w:w1:2', 3), 'r1');
  const held = store.getState().parts['r1:ev:e1'];
  assert.ok(held.type === 'data-source');
  assert.equal(held.data.title, 'Held source');
  assert.equal(store.getState().widgets.w1.lastGood?.version, 1);
  assert.equal(store.getState().widgets.w1.current.state, 'error');
});

test('late_progress_does_not_resurrect_finished_slots', () => {
  const store = createBoardStore({ reportId: 'terminal' });
  store.getState().applyPart(part('run', run, 'r:r1', 9), 'r1');
  store.getState().applyPart(part('progress', { ...progress, slotId: 'old-slot', label: 'Reading',
    stage: 'query', status: 'running', elapsedMs: 2 }, 'op:late', 3), 'r1');
  assert.equal(Object.keys(store.getState().slots).length, 0);
  assert.equal(store.getState().activeRuns.r1, false);
});

test('replaying_replaced_payloads_without_sequence_does_not_flash_loading', () => {
  const store = createBoardStore({ reportId: 'sdk-replay' });
  const loading = { ...part('widget', widget('w1', 1, 'loading'), 'w:w1:1'), seq: undefined };
  const ready = { ...part('widget', widget(), 'w:w1:1'), seq: undefined };
  store.getState().applyPart(loading, 'r1');
  store.getState().applyPart(ready, 'r1');
  const before = store.getState();
  store.getState().applyPart(loading, 'r1');
  assert.equal(store.getState(), before);
  store.getState().applyPart(ready, 'r1');
  assert.equal(store.getState(), before);
});

test('start_page_waits_for_coverage_and_keeps_unconnected_send_disabled', () => {
  const dom = new JSDOM(renderToStaticMarkup(<Start />));
  assert.equal(dom.window.document.querySelectorAll('.example-questions button').length, 0);
  assert.equal(dom.window.document.querySelector<HTMLButtonElement>('button[type="submit"]')?.disabled, true);
});

test('start_page_leaves_brand_and_theme_controls_to_the_app_shell', () => {
  const dom = new JSDOM(renderToStaticMarkup(<Start />));
  const group = dom.window.document.querySelector('.start-top [role="group"][aria-label="Colour theme"]');
  assert.equal(group, null);
  assert.equal(dom.window.document.querySelector('.start-brand'), null);
});

test('reopening_restores_server_messages_and_answered_question', () => {
  const store = createBoardStore({ reportId: 'reopened', choices: { 'choice-1': 'short' },
    userMessages: [{ id: 'u1', text: 'Compare the common annual period.', runId: 'r1' }] });
  store.getState().applyPart(part('question', question, 'q:choice-1'), 'r1');
  const markup = renderToStaticMarkup(<Workspace store={store} />);
  assert.match(markup, /Compare the common annual period/);
  assert.match(markup, /You chose/);
  assert.match(markup, /Use the common period/);
});

test('leaving_report_cancels_save_retries_and_keeps_layout_draft', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  let saves = 0;
  const store = createBoardStore({ reportId: 'leave', layoutRepository: {
    load: async () => ({report_version:0,layout:[]}), save: async () => { saves++; throw new Error('offline'); } } });
  store.getState().applyPart(part('widget', widget(), 'w:w1:1'), 'r1');
  store.getState().changeLayout([{ ...store.getState().layout[0], col: 1 }]);
  store.dispose();
  t.mock.timers.tick(10000);
  await Promise.resolve();
  assert.equal(saves, 0);
});

test('tile_version_undo_restores_assistant_content_and_keeps_one_tile_per_widget', async () => {
  const dom = new JSDOM('<div id="root"></div>', { url: 'https://example.org' });
  class ResizeObserver { observe() {} unobserve() {} disconnect() {} }
  Object.assign(globalThis, { window: dom.window, document: dom.window.document,
    HTMLElement: dom.window.HTMLElement, ResizeObserver, IS_REACT_ACT_ENVIRONMENT: true });
  const fixture=historyFixture();const base=fixture.snapshot();
  base.widgets.push(wireWidget(widget('w2',2)));base.layout.push({...base.layout[0],item_id:'w2',widget_version:2,row:4});
  fixture.commit(base,'chat','Added second result','assistant_edit');
  const updated=fixture.snapshot();updated.widgets[0]=wireWidget({...historyWidget(),version:4});updated.layout[0].widget_version=4;
  fixture.commit(updated,'chat','Updated Rail passengers','assistant_edit');
  const store = createBoardStore({ reportId: 'undo',layoutRepository:fixture.layout,historyRepository:fixture.history });
  await store.getState().loadLayout();
  const root = createRoot(document.getElementById('root')!);
  await act(async () => root.render(<Workspace store={store}/>));
  assert.equal(document.querySelector('.undo-toast'),null);
  await act(async()=>document.querySelector<HTMLButtonElement>('[aria-label="History: version 4 actions"]')!.click());
  const button = document.querySelector<HTMLButtonElement>('[aria-label="History: version 4 actions"]')!.nextElementSibling!.querySelector('button')!;
  await act(async () => button.dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true })));
  assert.equal(fixture.calls.at(-1)!.body.mode,'undo');
  assert.equal(store.getState().widgets.w1.current.version, 1);
  assert.equal(store.getState().reportVersion,4);
  assert.equal(document.querySelectorAll('[data-widget-id]').length, 2);
  await act(async () => root.unmount());
  store.dispose();
  dom.window.close();
});

test('aspect_summary_and_distinct_coverage_refusals', () => {
  const data = answer();
  assert.equal(summaryVerdict(data.verdicts), 'Not met');
  assert.equal(summaryVerdict([{ ...data.verdicts[1], label: 'met' }]), 'Met');
  assert.equal(summaryVerdict([]), 'Open');
  const dom = new JSDOM(renderToStaticMarkup(<Answer answer={{ ...data, status: 'refused', coverage: [
    { state: 'not_covered', detail: 'The report has not been collected.', scope: 'report', fetchCandidates: [] },
    { state: 'not_observed', detail: 'The held report was searched.', scope: 'claim', fetchCandidates: [] }],
    nextActions: [{ kind: 'fetch_source', ref: 'held-link-1', label: 'Fetch report' }] }} />));
  assert.match(dom.window.document.body.textContent!, /Not in the data held/);
  assert.match(dom.window.document.body.textContent!, /Searched; nothing matched/);
  assert.match(dom.window.document.body.textContent!, /The report has not been collected/);
  assert.match(dom.window.document.body.textContent!, /The held report was searched/);
  assert.doesNotMatch(dom.window.document.body.textContent!, /Request refused.*below/);
});

test('pointer_drag_updates_layout_and_resize_stops_at_minimum', async () => {
  const dom = new JSDOM('<div id="root"></div>', { url: 'https://example.org', pretendToBeVisual: true });
  const rect = { x: 0, y: 0, width: 1280, height: 900, top: 0, left: 0, right: 1280, bottom: 900, toJSON() {} };
  Object.defineProperty(dom.window.HTMLElement.prototype, 'getBoundingClientRect', { value() {
    if (this.classList.contains('board-end-drop')) {
      const top = Number.parseFloat(this.style.top);
      return { ...rect, top, y: top, height: 168, bottom: top + 168 };
    }
    return rect;
  } });
  Object.defineProperty(dom.window.HTMLElement.prototype, 'clientWidth', { get: () => 1280 });
  Object.defineProperty(dom.window.HTMLElement.prototype, 'offsetParent', { get: () => dom.window.document.body });
  class ResizeObserver { observe() {} unobserve() {} disconnect() {} }
  Object.assign(globalThis, { window: dom.window, document: dom.window.document, HTMLElement: dom.window.HTMLElement,
    Element: dom.window.Element, Node: dom.window.Node, ResizeObserver,
    requestAnimationFrame: dom.window.requestAnimationFrame.bind(dom.window),
    cancelAnimationFrame: dom.window.cancelAnimationFrame.bind(dom.window), IS_REACT_ACT_ENVIRONMENT: true });
  const store = createBoardStore({ reportId: 'pointer' });
  store.getState().applyPart(part('widget', widget(), 'w:w1:1'), 'r1');
  store.getState().changeLayout([{...store.getState().layout[0],width:6}]);
  const root = createRoot(document.getElementById('root')!);
  let renderedWidth = 0;
  await act(async () => root.render(<Board store={store} rendererHost={{ supports: () => true,
    render: (_widget, size) => { renderedWidth = size.width; return <span>Supplied view</span>; } }} />));
  assert.equal(renderedWidth, 1280, 'Renderer dimensions follow its container');
  const mouse = async (target: EventTarget, type: string, x: number, y: number) => {
    await act(async () => target.dispatchEvent(new dom.window.MouseEvent(type,
      { bubbles: true, cancelable: true, clientX: x, clientY: y, buttons: type === 'mouseup' ? 0 : 1 })));
  };
  const handle = document.querySelector('.tile-drag')!;
  await mouse(handle, 'mousedown', 30, 20);
  await mouse(document, 'mousemove', 40, 20);
  await mouse(document, 'mousemove', 340, 20);
  await mouse(document, 'mouseup', 340, 20);
  assert.equal(store.getState().layout[0].col, 3);
  const resize = document.querySelector('.tile-resize-se')!;
  await mouse(resize, 'mousedown', 900, 300);
  await mouse(document, 'mousemove', 300, 60);
  await mouse(document, 'mouseup', 300, 60);
  assert.equal(store.getState().layout[0].width, 4);
  assert.equal(store.getState().layout[0].height, 5);
  await mouse(handle, 'mousedown', 30, 20);
  await mouse(document, 'mousemove', 40, 20);
  await mouse(document, 'mousemove', 1600, 20);
  await mouse(document, 'mouseup', 1600, 20);
  assert.equal(store.getState().layout[0].col, 3, 'Dropping outside the board cancels the move');
  await act(async () => root.unmount());
  dom.window.close();
});

test('failed_layout_save_keeps_draft_and_retries_without_losing_newer_edits', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  let attempts = 0;
  let saved: LayoutItem[] = [];
  const drafts = new Map<string, string>();
  const store = createBoardStore({ reportId: 'retry', layoutRepository: {
    load: async () => ({report_version:0,layout:[]}), save: async (_, request) => {
      if (++attempts === 1) throw new Error('offline');
      saved = request.layout; return {report_version:request.base_version+1,layout:saved};
    } }, draftStorage: {
      getItem: key => drafts.get(key) ?? null,
      setItem: (key, value) => { drafts.set(key, value); },
      removeItem: key => { drafts.delete(key); },
    } });
  store.getState().applyPart(part('widget', widget(), 'w:w1:1'), 'r1');
  store.getState().changeLayout([{ ...store.getState().layout[0], width:6, col: 2 }]);
  t.mock.timers.tick(3000);
  for(let i=0;i<8;i++)await Promise.resolve();
  assert.equal(store.getState().saveState, 'retrying');
  assert.equal(drafts.size, 1);
  store.getState().changeLayout([{ ...store.getState().layout[0], col: 4 }]);
  t.mock.timers.tick(3000);
  for(let i=0;i<8;i++)await Promise.resolve();
  // Resolve the failed predecessor receipt before sending the newer gesture.
  t.mock.timers.tick(3000);
  for(let i=0;i<8;i++)await Promise.resolve();
  assert.equal(saved[0].col, 4);
  assert.equal(store.getState().saveState, 'saved');
  assert.equal(drafts.size, 0);
});

test('missing_spec_and_not_applicable_cells_do_not_crash_or_create_gaps', async () => {
  const { Tile } = await import('../Tile');
  const loading = { ...widget(), spec: null, state: 'loading' as const };
  assert.match(renderToStaticMarkup(<Tile entry={{ current: loading }} />), /Loading view/);
  const notApplicable = { ...cell(null), missing_reason: 'not_applicable' as const };
  assert.doesNotMatch(renderToStaticMarkup(<Tile entry={{ current: { ...widget(), cells: [notApplicable] } }} />), /gap 1/);
});

test('composer_keeps_draft_and_pins_selection_while_a_run_is_active', async () => {
  const dom = new JSDOM('<div id="root"></div>', { url: 'https://example.org' });
  Object.assign(globalThis, { window: dom.window, document: dom.window.document,
    HTMLElement: dom.window.HTMLElement, IS_REACT_ACT_ENVIRONMENT: true });
  const store = createBoardStore({ reportId: 'composer' });
  store.getState().select({ widgetId: 'w1', version: 1 });
  store.getState().applyPart(part('widget', widget('w1', 2), 'w:w1:2'), 'r1');
  store.getState().applyPart(part('progress', { ...progress, operationId: 'read', stage: 'query',
    status: 'running', label: 'Reading', elapsedMs: 1 }, 'op:read'), 'r1');
  const root = createRoot(document.getElementById('root')!);
  await act(async () => root.render(<Composer store={store} onSend={() => { throw new Error('offline'); }} />));
  assert.equal(document.querySelector<HTMLButtonElement>('button[aria-label="Stop"]')?.disabled, true);
  assert.match(document.body.textContent!, /About: Synthetic comparison/);
  assert.doesNotMatch(document.body.textContent!, /whole widget · v1/);
  assert.equal(store.getState().selection?.version, 1);
  await act(async () => root.unmount());
  dom.window.close();
});


test('start_page_only_advertises_examples_returned_by_coverage', async () => {
  const dom = new JSDOM('<div id="root"></div>', { url: 'https://example.org' });
  Object.assign(globalThis, { window: dom.window, document: dom.window.document,
    HTMLElement: dom.window.HTMLElement, IS_REACT_ACT_ENVIRONMENT: true });
  const original = globalThis.fetch;
  const questions = [{id:'change',kind:'change',skill:'statistics',text:'How did rail freight in Austria change from 2019 to 2020?',shows:'Change'},
    {id:'compare',kind:'compare',skill:'statistics',text:'Compare passengers in Hungary and Austria in 2010.',shows:'Two countries'}];
  globalThis.fetch = async (url) => {
    assert.equal(url, '/api/capabilities');
    return new Response(JSON.stringify({ examples: questions }), { status: 200 });
  };
  const root = createRoot(document.getElementById('root')!);
  try {
    await act(async () => root.render(<Start />));
    assert.deepEqual([...document.querySelectorAll('.example-questions .example-text')].map(b => b.textContent), questions.map(q => q.text));
    assert.doesNotMatch(document.body.textContent!, /Koralm|Brenner|late openings/);
  } finally {
    await act(async () => root.unmount()); globalThis.fetch = original; dom.window.close();
  }
});

test('capability_answer_shows_covered_definitions_and_units', () => {
  const dom = new JSDOM(renderToStaticMarkup(<Answer answer={{ ...answer(), answerType: 'coverage', claims: [], verdicts: [],
    coverage: [{ state: 'covered', scope: 'Rail freight', detail: 'Goods carried by rail. Unit: THS_T.', fetchCandidates: [] }] }} />));
  assert.match(dom.window.document.body.textContent!, /Rail freight/);
  assert.match(dom.window.document.body.textContent!, /Goods carried by rail. Unit: THS_T/);
});
