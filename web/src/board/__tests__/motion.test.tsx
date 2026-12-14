// Tile edges, size coalescing and the resizable conversation panel. Synthetic fixtures only.
import React, { act } from 'react';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRoot } from 'react-dom/client';
import { JSDOM } from 'jsdom';
import { createBoardStore } from '../store';
import { Board } from '../Board';
import { Tile } from '../Tile';
import { Workspace } from '../Workspace';
import { CHAT_WIDTH, clampChatWidth } from '../PanelResizer';
import { part, widget } from './fixtures';

function browser(storage: 'ok' | 'throws' = 'ok') {
  const dom = new JSDOM('<div id="root"></div>', { url: 'https://example.org', pretendToBeVisual: true });
  Object.defineProperty(dom.window, 'innerWidth', { value: 1440, configurable: true });
  const rect = { x: 0, y: 0, width: 1440, height: 900, top: 0, left: 0, right: 1440, bottom: 900, toJSON() {} };
  Object.defineProperty(dom.window.HTMLElement.prototype, 'getBoundingClientRect', { value: () => rect });
  Object.defineProperty(dom.window.HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => 1280 });
  Object.defineProperty(dom.window.HTMLElement.prototype, 'offsetParent', { get: () => dom.window.document.body });
  if (storage === 'throws') Object.defineProperty(dom.window, 'localStorage', { get() { throw new Error('denied'); } });
  const observers: { callback: () => void; targets: Element[] }[] = [];
  class ResizeObserver {
    entry: { callback: () => void; targets: Element[] };
    constructor(callback: () => void) { this.entry = { callback, targets: [] }; observers.push(this.entry); }
    observe(target: Element) { this.entry.targets.push(target); }
    unobserve() {}
    disconnect() { this.entry.targets = []; }
  }
  Object.assign(globalThis, { window: dom.window, document: dom.window.document, HTMLElement: dom.window.HTMLElement,
    Element: dom.window.Element, Node: dom.window.Node, ResizeObserver,
    requestAnimationFrame: dom.window.requestAnimationFrame.bind(dom.window),
    cancelAnimationFrame: dom.window.cancelAnimationFrame.bind(dom.window), IS_REACT_ACT_ENVIRONMENT: true });
  const frame = () => act(async () => { await new Promise(resolve => dom.window.requestAnimationFrame(() => resolve(undefined))); });
  const notify = (target: Element) => observers.filter(o => o.targets.includes(target)).forEach(o => o.callback());
  return { dom, frame, notify };
}
const host = { supports: () => true, render: () => <span>Supplied view</span> };

test('tile_edges_are_resize_grips_and_the_footer_exposes_version_actions', async () => {
  const { dom } = browser();
  const store = createBoardStore({ reportId: 'edges' });
  store.getState().applyPart(part('widget', widget(), 'w:w1:1'), 'r1');
  const root = createRoot(document.getElementById('root')!);
  await act(async () => root.render(<Board store={store} rendererHost={host} />));
  const grips = [...document.querySelectorAll('.tile-resize')];
  assert.deepEqual(grips.map(g => g.getAttribute('data-axis')), ['e', 's', 'se']);
  assert.ok(grips.every(g => g.getAttribute('title')?.startsWith('Resize')), 'each grip says what it does');
  assert.equal(document.querySelectorAll('.react-resizable-handle').length, 0, 'no library chevron handles');
  const footer = document.querySelector('.tile-footer')!;
  assert.equal(footer.querySelector('button[aria-label^="Show values and sources"]'),null,'no values panel for empty fixture rows');
  assert.doesNotMatch(footer.textContent!, /Built from/);
  const version = footer.querySelector<HTMLButtonElement>('[aria-label="History: version 1 actions"]')!;
  assert.match(version.textContent!, /History/);
  await act(async()=>version.click());
  assert.equal(version.getAttribute('aria-expanded'),'true');
  await act(async () => root.unmount());
  dom.window.close();
});

test('tile_size_updates_are_coalesced_to_one_per_frame', async () => {
  const { dom, frame, notify } = browser();
  const store = createBoardStore({ reportId: 'coalesce' });
  store.getState().applyPart(part('widget', widget(), 'w:w1:1'), 'r1');
  const sizes: number[] = [];
  let width = 400;
  Object.defineProperty(dom.window.HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => width });
  const root = createRoot(document.getElementById('root')!);
  await act(async () => root.render(<Tile entry={store.getState().widgets.w1}
    rendererHost={{ supports: () => true, render: (_w, size) => { sizes.push(size.width); return <span />; } }} />));
  const body = document.querySelector('.tile-body')!;
  const before = sizes.length;
  for (const next of [410, 420, 430, 440, 450, 460, 470, 480, 490, 500]) { width = next; notify(body); }
  await frame();
  assert.equal(sizes.length - before, 1, 'ten observer callbacks in one frame give one render');
  assert.equal(sizes.at(-1), 500, 'the render uses the latest size');
  await act(async () => root.unmount());
  dom.window.close();
});

test('conversation_panel_resizes_by_keyboard_and_pointer_and_remembers_its_width', async () => {
  const { dom } = browser();
  // Awaited events can cross a real frame boundary under load. Advance this
  // test's frame clock explicitly so the coalescing assertion stays meaningful.
  const frames = new Map<number, FrameRequestCallback>();
  let frameId = 0;
  Object.assign(globalThis, {
    requestAnimationFrame: (callback: FrameRequestCallback) => { frames.set(++frameId, callback); return frameId; },
    cancelAnimationFrame: (id: number) => { frames.delete(id); },
  });
  const frame = () => act(async () => {
    const pending = [...frames.values()]; frames.clear();
    pending.forEach(callback => callback(0));
  });
  dom.window.localStorage.setItem('railway.chat', JSON.stringify({ width: 480, collapsed: false }));
  const store = createBoardStore({ reportId: 'panel' });
  const root = createRoot(document.getElementById('root')!);
  await act(async () => root.render(<Workspace store={store} rendererHost={host} />));
  const shell = document.querySelector<HTMLElement>('.workspace-shell')!;
  const handle = document.querySelector<HTMLElement>('[role=separator]')!;
  assert.equal(handle.getAttribute('aria-label'), 'Resize conversation panel');
  assert.equal(handle.getAttribute('aria-controls'), 'conversation-panel');
  assert.ok(document.getElementById('conversation-panel')?.querySelector('[aria-label=Conversation]'));
  assert.equal(handle.tabIndex, 0, 'keyboard reachable');
  assert.equal(handle.getAttribute('aria-valuenow'), '480', 'the remembered width is restored');
  assert.equal(shell.style.getPropertyValue('--chat-width'), '480px');
  const key = (k: string, shiftKey = false) => act(async () => handle.dispatchEvent(new dom.window.KeyboardEvent('keydown', { key: k, shiftKey, bubbles: true })));
  await key('ArrowLeft');
  assert.equal(handle.getAttribute('aria-valuenow'), '496', 'ArrowLeft widens the conversation');
  await key('ArrowRight', true);
  assert.equal(handle.getAttribute('aria-valuenow'), '432', 'Shift moves four steps');
  await key('Home');
  assert.equal(handle.getAttribute('aria-valuenow'), String(CHAT_WIDTH.min));
  await key('ArrowRight');
  assert.equal(handle.getAttribute('aria-valuenow'), String(CHAT_WIDTH.min), 'clamped at the minimum');
  await key('End');
  assert.equal(handle.getAttribute('aria-valuenow'), String(clampChatWidth(CHAT_WIDTH.max, 1440)), 'End respects the board minimum');
  assert.equal(JSON.parse(dom.window.localStorage.getItem('railway.chat')!).width, Number(handle.getAttribute('aria-valuenow')));
  await act(async () => handle.dispatchEvent(new dom.window.MouseEvent('dblclick', { bubbles: true })));
  assert.equal(handle.getAttribute('aria-valuenow'), String(CHAT_WIDTH.default), 'double-click resets');
  // Pointer: moves paint the CSS variable at most once per frame; release commits.
  Object.assign(handle, { setPointerCapture() {} });
  const pointer = (type: string, clientX: number) => act(async () => handle.dispatchEvent(Object.assign(
    new dom.window.MouseEvent(type, { bubbles: true, clientX, button: 0 }), { pointerId: 1 })));
  await pointer('pointerdown', 1040);
  assert.ok(shell.hasAttribute('data-panel-resizing'), 'the board stops gliding while the panel moves');
  await pointer('pointermove', 1000);
  await pointer('pointermove', 900);
  assert.equal(shell.style.getPropertyValue('--chat-width'), `${CHAT_WIDTH.default}px`, 'nothing painted before the frame');
  await frame();
  assert.equal(shell.style.getPropertyValue('--chat-width'), '540px', 'one paint with the latest pointer position');
  await pointer('pointerup', 900);
  assert.ok(!shell.hasAttribute('data-panel-resizing'));
  assert.equal(handle.getAttribute('aria-valuenow'), '540');
  assert.deepEqual(JSON.parse(dom.window.localStorage.getItem('railway.chat')!), { width: 540, collapsed: false });
  await act(async () => root.unmount());
  dom.window.close();
});

test('conversation_panel_works_when_browser_storage_is_unavailable', async () => {
  const { dom } = browser('throws');
  const store = createBoardStore({ reportId: 'nostorage' });
  const root = createRoot(document.getElementById('root')!);
  await act(async () => root.render(<Workspace store={store} rendererHost={host} />));
  const handle = document.querySelector<HTMLElement>('[role=separator]')!;
  assert.equal(handle.getAttribute('aria-valuenow'), String(CHAT_WIDTH.default));
  await act(async () => handle.dispatchEvent(new dom.window.KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true })));
  assert.equal(handle.getAttribute('aria-valuenow'), String(CHAT_WIDTH.default + CHAT_WIDTH.step));
  await act(async () => root.unmount());
  dom.window.close();
});

test('narrow_screens_get_a_conversation_drawer_with_a_close_path', async () => {
  const { dom } = browser();
  Object.defineProperty(dom.window, 'innerWidth', { value: 800, configurable: true });
  const store = createBoardStore({ reportId: 'drawer' });
  const root = createRoot(document.getElementById('root')!);
  await act(async () => root.render(<Workspace store={store} rendererHost={host} />));
  const shell = document.querySelector<HTMLElement>('.workspace-shell')!;
  const toggle = document.querySelector<HTMLButtonElement>('.chat-toggle')!;
  assert.equal(toggle.getAttribute('aria-expanded'), 'false');
  await act(async () => toggle.click());
  assert.ok(shell.hasAttribute('data-chat-open'));
  assert.equal(document.activeElement, document.querySelector('.dock-close'), 'focus moves into the drawer');
  await act(async () => dom.window.dispatchEvent(new dom.window.KeyboardEvent('keydown', { key: 'Escape' })));
  assert.ok(!shell.hasAttribute('data-chat-open'), 'Escape closes it');
  assert.equal(document.activeElement, toggle, 'focus returns to the toggle');
  await act(async () => root.unmount());
  dom.window.close();
});
