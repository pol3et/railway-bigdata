import React, { act } from 'react';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRoot } from 'react-dom/client';
import { JSDOM } from 'jsdom';
import { Board } from '../Board';
import { createBoardStore } from '../store';
import { part, widget } from './fixtures';

async function setup(width = 1000, readOnly = false) {
  const dom = new JSDOM('<div id="root"></div>', { url: 'https://example.org', pretendToBeVisual: true });
  const bounds = { x: 0, y: 0, width, height: 600, top: 0, left: 0, right: width, bottom: 600, toJSON() {} };
  Object.defineProperty(dom.window.HTMLElement.prototype, 'clientWidth', { get: () => width });
  Object.defineProperty(dom.window.HTMLElement.prototype, 'getBoundingClientRect', { value() {
    return this.classList.contains('board-end-drop') ? { ...bounds, top: 420, bottom: 588 } : bounds;
  } });
  Object.defineProperty(dom.window.HTMLElement.prototype, 'offsetParent', { get() { return this.parentElement; } });
  Object.assign(globalThis, { window: dom.window, document: dom.window.document, HTMLElement: dom.window.HTMLElement,
    Element: dom.window.Element, Node: dom.window.Node,
    ResizeObserver: class { observe() {} disconnect() {} unobserve() {} },
    requestAnimationFrame: dom.window.requestAnimationFrame.bind(dom.window),
    cancelAnimationFrame: dom.window.cancelAnimationFrame.bind(dom.window), IS_REACT_ACT_ENVIRONMENT: true });
  const saves: unknown[] = [];
  const store = createBoardStore({ reportId: 'scroll', layoutRepository: {
    load: async () => ({report_version:0,layout:[]}), save: async (_id, request) => { saves.push(request); return { report_version: request.base_version + 1, layout: request.layout }; },
  } });
  for (const id of ['first', 'last']) store.getState().applyPart(part('widget', widget(id), `w:${id}:1`), 'run');
  store.setState({ layout: store.getState().layout.map((item, i) => ({ ...item, col: 0, row: i * 4, width: 12, height: 4 })) });
  const root = createRoot(document.getElementById('root')!);
  let mounts = 0;
  function View() { React.useEffect(() => { mounts++; }, []); return <input defaultValue="kept draft" />; }
  await act(async () => root.render(<Board store={store} readOnly={readOnly} rendererHost={{ supports: () => true, render: () => <View /> }} />));
  const mouse = async (target: Element | Document, type: string, x: number, y: number) => {
    await act(async () => target.dispatchEvent(new dom.window.MouseEvent(type, { bubbles: true, clientX: x, clientY: y, button: 0, buttons: type === 'mouseup' ? 0 : 1 })));
  };
  const start = async () => { await mouse(document.querySelector('.tile-drag')!, 'mousedown', 100, 100); await mouse(document, 'mousemove', 110, 110); };
  const close = async () => { await mouse(document, 'mouseup', -1, -1); store.dispose(); await act(async () => root.unmount()); dom.window.close(); };
  return { store, saves, mouse, start, close, mounts: () => mounts };
}

test('outside drop preserves mounted content and the saved layout', async () => {
  const f = await setup();
  try {
    const before = structuredClone(f.store.getState().layout), grid = document.querySelector('.react-grid-layout');
    const input = document.querySelector('input')!; input.value = 'unsaved view state';
    const mounts = f.mounts();
    await f.start(); await f.mouse(document, 'mousemove', 1200, 400); await f.mouse(document, 'mouseup', 1200, 400);
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 80)); });
    assert.equal(document.querySelector('.react-grid-layout'), grid, 'grid must glide back without remount');
    assert.equal(document.querySelector('input'), input);
    assert.equal(input.value, 'unsaved view state'); assert.equal(f.mounts(), mounts);
    assert.deepEqual(f.store.getState().layout, before); assert.equal(f.saves.length, 0);
  } finally { await f.close(); }
});

for (const width of [1000, 390]) test(`end drop places the first widget below the last and saves once at ${width}px`, async () => {
  const f = await setup(width);
  try {
    await f.start();
    assert.ok(document.querySelector('.board-end-drop'), 'drag exposes the two-row end target');
    await f.mouse(document, 'mousemove', 150, 500); await f.mouse(document, 'mouseup', 150, 500);
    const first = f.store.getState().layout.find(item => item.item_id === 'first')!;
    const last = f.store.getState().layout.find(item => item.item_id === 'last')!;
    assert.ok(first.row >= last.row + last.height, 'end target wins over vertical compaction');
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 850)); });
    assert.equal(f.saves.length, 1); assert.equal(document.querySelector('.board-end-drop'), null);
  } finally { await f.close(); }
});

test('read-only board never exposes a drop target or changes layout', async () => {
  const f = await setup(1000, true);
  try {
    const before = structuredClone(f.store.getState().layout);
    await f.start(); await f.mouse(document, 'mouseup', 150, 500);
    assert.equal(document.querySelector('.board-end-drop'), null);
    assert.deepEqual(f.store.getState().layout, before);
  } finally { await f.close(); }
});

for (const width of [1000, 390]) test(`place last survives compaction without widening half-row widgets at ${width}px`, async () => {
  const f = await setup(width);
  try {
    await act(async () => f.store.setState({layout:f.store.getState().layout.map((item,i)=>({...item,col:i*6,row:0,width:6}))}));
    await f.start(); await f.mouse(document,'mousemove',150,500); await f.mouse(document,'mouseup',150,500);
    const layout=f.store.getState().layout, first=layout.find(i=>i.item_id==='first')!, last=layout.find(i=>i.item_id==='last')!;
    assert.equal(first.width,6); assert.equal(last.width,6);
    assert.ok(first.row>=last.row+last.height);
    assert.ok(first.col < last.col+last.width && first.col+first.width > last.col, 'last tile shares deepest columns so reload cannot backfill it');
  } finally { await f.close(); }
});
