import React, { act } from 'react';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { renderToStaticMarkup } from 'react-dom/server';
import { createRoot } from 'react-dom/client';
import { JSDOM } from 'jsdom';
import { createBoardStore } from '../store';
import { Tile } from '../Tile';
import { Workspace } from '../Workspace';
import { Answer } from '../../conversation/cards/Answer';
import { Question } from '../../conversation/cards/Question';
import { answer, bindings, cell, examples, part, progress, question, run, widget } from './fixtures';
import type { LayoutItem, LayoutRepository } from '../types';

const host = { supports: () => true,
  render: () => <div aria-label="Supplied renderer">Server layer table</div> };
const html = (element: React.ReactNode) => renderToStaticMarkup(element);

test('board_replays_each_example', () => {
  for (const example of examples) {
    const store = createBoardStore({ reportId: example.name });
    example.parts.forEach(p => store.getState().applyPart(p, example.name));
    const markup = html(<Workspace store={store} rendererHost={host} answerBindings={bindings} />);
    const dom = new JSDOM(markup);
    assert.equal(dom.window.document.querySelectorAll('[data-widget-id]').length, example.tiles);
    assert.match(markup, /Conversation/);
    if (example.name === 'audit') {
      assert.equal(dom.window.document.querySelectorAll('[data-aspect]').length, 3);
      assert.match(markup, /excerpt-based/);
    }
    if (example.name === 'widget-followup') assert.match(markup, /History: version 4 actions/);
    if (example.name === 'document-question') assert.match(markup, /Synthetic document/);
  }
});

test('same_part_replay_is_idempotent', () => {
  const store = createBoardStore({ reportId: 'replay' });
  const p = part('widget', widget(), 'w:w1:1');
  store.getState().applyPart(p, 'r1');
  const first = store.getState();
  store.getState().applyPart(p, 'r1');
  assert.equal(store.getState(), first);
  store.getState().applyPart(part('progress', { ...progress, operationId: 'o1', status: 'running',
    stage: 'read', label: 'Reading', elapsedMs: 2 }, 'op:o1', 2), 'r1');
  store.getState().applyPart(part('progress', { ...progress, operationId: 'o1', status: 'done',
    stage: 'read', label: 'Read', elapsedMs: 4 }, 'op:o1', 3), 'r1');
  const applied = store.getState().parts['r1:op:o1'];
  assert.ok(applied.type === 'data-progress');
  assert.equal(applied.data.status, 'done');
});

test('new_version_replaces_same_tile', () => {
  const store = createBoardStore({ reportId: 'versions' });
  store.getState().applyPart(part('widget', widget(), 'w:w1:1'), 'r1');
  const position = store.getState().layout[0];
  store.getState().applyPart(part('widget', widget('w1', 2), 'w:w1:2', 2), 'r1');
  store.getState().applyPart(part('widget', widget('w1', 1), 'w:w1:1', 3), 'r1');
  assert.equal(Object.keys(store.getState().widgets).length, 1);
  assert.equal(store.getState().widgets.w1.current.version, 2);
  assert.equal(store.getState().layout[0].col, position.col);
  assert.equal(store.getState().layout[0].width, position.width);
  assert.equal(store.getState().layout[0].widget_version, 2);
});

test('all_tile_states_visible', () => {
  for (const [state, expected] of [['loading', 'Loading'], ['ready', 'Server layer table'],
    ['empty', 'No observations'], ['error', 'could not'], ['previous_version', 'Previous version']] as const) {
    const current = widget('w1', 2, state);
    const markup = html(<Tile entry={{ current, lastGood: state === 'loading' ? undefined : widget() }} rendererHost={host} />);
    assert.match(markup, new RegExp(expected));
  }
  const store = createBoardStore({ reportId: 'slots' });
  store.getState().applyPart(examples[1].parts[0], 'r1');
  let markup = html(<Workspace store={store} rendererHost={host} />);
  assert.match(markup, /Reading the annual table/);
  assert.doesNotMatch(markup, /1\.2 s/, 'elapsed time appears only after five seconds');
  store.getState().applyPart(part('question', question, 'q:choice-1', 2), 'r1');
  markup = html(<Workspace store={store} rendererHost={host} />);
  assert.match(markup, /Waiting for your choice/);
  store.getState().applyPart(part('run', run, 'r:r1', 3), 'r1');
  assert.equal(Object.keys(store.getState().slots).length, 0);
  const partial = { ...widget(), cells: [cell(null)] };
  assert.match(html(<Tile entry={{ current: partial }} rendererHost={host} />), /1 of 1 values missing/);
});

test('question_pick_preserves_choice', async () => {
  const dom = new JSDOM('<div id="root"></div>', { url: 'https://example.org' });
  Object.assign(globalThis, { window: dom.window, document: dom.window.document,
    HTMLElement: dom.window.HTMLElement, IS_REACT_ACT_ENVIRONMENT: true });
  const store = createBoardStore({ reportId: 'question' });
  store.getState().applyPart(part('question', question, 'q:choice-1'), 'r1');
  const requests: unknown[] = [];
  const root = createRoot(document.getElementById('root')!);
  await act(async () => root.render(<Question question={question} store={store}
    onAnswer={request => { requests.push(request); }} />));
  const button = [...document.querySelectorAll('button')].find(b => b.textContent?.includes('common period'))!;
  await act(async () => button.dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true })));
  assert.deepEqual(requests, [{ answerTo: { questionId: 'choice-1', choiceId: 'short' } }]);
  assert.match(document.body.textContent!, /Use the common period/);
  assert.match(document.body.textContent!, /You chose/);
  store.getState().applyPart(part('question', question, 'q:choice-1'), 'r1');
  assert.equal(store.getState().choices['choice-1'], 'short');
  await act(async () => root.unmount());
  dom.window.close();
});

test('answer_has_only_resolved_values', () => {
  const valid = html(<Answer answer={answer()} bindings={bindings} />);
  assert.match(valid, /3\.000000000001/);
  assert.doesNotMatch(valid, /\{v1\}/);
  assert.match(valid, /data-value-ref="v1"/);
  const malicious = answer();
  malicious.claims[0].text = 'The result is 999 and {v1}.';
  assert.doesNotMatch(html(<Answer answer={malicious} bindings={bindings} />), /999/);
  const unresolved = answer();
  unresolved.claims[0].text = 'Unknown {v999}.';
  assert.doesNotMatch(html(<Answer answer={unresolved} />), /\{v999\}/);
  assert.match(html(<Answer answer={unresolved} />), /unavailable/i);
});

test('layout_survives_reload', async () => {
  let saved: LayoutItem[] | null = null;
  const repository: LayoutRepository = { load: async () => ({report_version:saved?1:0,layout:saved??[]}), save: async (_, request) => { saved = structuredClone(request.layout); return {report_version:request.base_version+1,layout:saved}; } };
  const store = createBoardStore({ reportId: 'layout', layoutRepository: repository });
  store.getState().applyPart(part('widget', widget(), 'w:w1:1'), 'r1');
  store.getState().changeLayout([{ ...store.getState().layout[0], col: 4, width: 2, height: 1 }]);
  assert.equal(store.getState().layout[0].width, 4);
  assert.equal(store.getState().layout[0].height, 5);
  await new Promise(resolve => setTimeout(resolve, 3050));
  const reopened = createBoardStore({ reportId: 'layout', layoutRepository: repository });
  await reopened.getState().loadLayout();
  reopened.getState().applyPart(part('widget', widget(), 'w:w1:1'), 'r1');
  assert.equal(reopened.getState().layout[0].col, 4);
  assert.equal(reopened.getState().layout[0].width, 4);
  assert.equal(reopened.getState().layout[0].height, 5);
  assert.equal(reopened.getState().saveState, 'saved');
  assert.doesNotMatch(JSON.stringify(saved), /renderTables|3\.000/);
});

test('unknown_preset_has_safe_fallback', () => {
  const unknown = widget();
  (unknown.spec!.view as { preset: string }).preset = 'future_view';
  const before = structuredClone(unknown);
  const markup = html(<Tile entry={{ current: unknown }} rendererHost={{ ...host, supports: () => false }} />);
  assert.match(markup, /needs a newer app/);
  assert.deepEqual(unknown, before);
});
