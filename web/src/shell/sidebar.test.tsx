import React, { act } from 'react';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { JSDOM } from 'jsdom';
import { createBoardStore } from '../board/store';
import { reportRepository } from '../reports/repository';
import type { ReportListItem } from '../generated/contracts';

const date = (days: number) => { const d = new Date(); d.setDate(d.getDate() - days); return d.toISOString(); };
const item = (id: string, title: string, days = 0): ReportListItem => ({ report_id: id, conversation_id: id,
  title, created_at: date(days), updated_at: date(days), status: 'active', running: false, report_version: 3 });
const initial = () => [ { ...item('current', 'Rail passengers'), running: true }, item('yesterday', 'Freight', 1),
  item('week', 'Rail investment', 4), item('old', 'Rail network', 20) ];
const wait = async () => { await act(async () => { await new Promise(r => setTimeout(r, 30)); }); };

async function setup(t: any, options: { failed?: boolean; blockedStorage?: boolean; workspace?: boolean; items?: ReportListItem[] } = {}) {
  const dom = new JSDOM('<div id="root"></div>', { url: 'http://railway.test/r/current', pretendToBeVisual: true });
  Object.assign(globalThis, { window: dom.window, document: dom.window.document, HTMLElement: dom.window.HTMLElement,
    IS_REACT_ACT_ENVIRONMENT: true, ResizeObserver: class { observe() {} disconnect() {} },
    requestAnimationFrame: dom.window.requestAnimationFrame.bind(dom.window), cancelAnimationFrame: dom.window.cancelAnimationFrame.bind(dom.window) });
  Object.defineProperty(dom.window, 'innerWidth', { value: 1440, configurable: true });
  const { createRoot } = await import('react-dom/client');
  const { AppShellFrame } = await import('./AppShellFrame');
  const { Workspace } = await import('../board/Workspace');
  const { QueryClient } = await import('@tanstack/react-query');
  const client = new QueryClient({ defaultOptions: { queries: { gcTime: 0 } } });
  if (options.blockedStorage) Object.defineProperty(dom.window, 'localStorage', { get() { throw Error('storage denied'); } });
  let rows = options.items ?? initial(), listFailed = options.failed ?? false, renameFailed = false;
  const requests: { method: string; path: string; body: any }[] = [];
  t.mock.method(globalThis, 'fetch', async (input: any, init: any) => {
    const url = new URL(String(input), 'http://railway.test');
    const body = init?.body ? JSON.parse(init.body) : undefined;
    requests.push({ method: init?.method ?? 'GET', path: url.pathname, body });
    if (url.pathname === '/api/reports') return new Response(JSON.stringify(listFailed ? {} : {
      schema_version: 1, items: rows.filter(r => r.status === url.searchParams.get('status')), next_cursor: null,
    }), { status: listFailed ? 503 : 200 });
    const id = url.pathname.split('/')[3], row = rows.find(r => r.report_id === id)!;
    if (init.method === 'PATCH') {
      if (renameFailed) return new Response('{}', { status: 503 });
      row.title = body.title || 'Server title';
      return Response.json({ schema_version: 1, report_id: id, title: row.title, report_version: row.report_version });
    }
    row.status = url.pathname.endsWith('/trash') ? 'trashed' : 'active';
    return Response.json({ schema_version: 1, report_id: id, conversation_id: id, status: row.status });
  });
  const store = createBoardStore({ reportId: 'current' });
  const navigations: string[] = [];
  let root = createRoot(document.getElementById('root')!);
  const render = () => root.render(<AppShellFrame pathname="/r/current" navigate={path => navigations.push(path)} repository={reportRepository()} queryClient={client}>
    {options.workspace ? <Workspace store={store} title="Rail passengers" /> : <main><button>Open report still works</button></main>}
  </AppShellFrame>);
  await act(async () => render()); await wait();
  t.after(async () => { await act(async () => root.unmount()); client.clear(); store.dispose(); dom.window.close(); });
  const button = (label: string) => {
    const found = [...document.querySelectorAll<HTMLButtonElement>('button')].find(b => b.getAttribute('aria-label') === label || b.textContent?.trim() === label);
    assert.ok(found, `button ${label} exists`); return found;
  };
  const click = async (label: string) => { await act(async () => button(label).click()); await wait(); };
  const key = async (target: Element | Window, key: string, props = {}) => {
    await act(async () => target.dispatchEvent(new dom.window.KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...props }))); await wait();
  };
  const input = async (label: string, value: string) => {
    const field = document.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`)!;
    assert.ok(field, `input ${label} exists`);
    await act(async () => { Object.getOwnPropertyDescriptor(dom.window.HTMLInputElement.prototype, 'value')!.set!.call(field, value);
      field.dispatchEvent(new dom.window.Event('input', { bubbles: true })); }); return field;
  };
  return { dom, requests, navigations, button, click, key, input, store,
    failList: (failed: boolean) => { listFailed = failed; }, failRename: (failed: boolean) => { renameFailed = failed; },
    remount: async () => { await act(async () => root.unmount()); root = createRoot(document.getElementById('root')!); await act(async () => render()); await wait(); } };
}

test('A1 reports group by day, identify current/running report and filter loaded titles', async t => {
  const ui = await setup(t);
  for (const label of ['Today', 'Yesterday', 'Previous 7 days', 'Older']) assert.match(document.body.textContent!, new RegExp(label));
  assert.equal(document.querySelector('a[aria-current="page"]')?.textContent, 'Rail passengers');
  assert.ok(document.querySelector('.report-running[aria-label="Working"]'));
  await ui.input('Search reports', 'FREIGHT');
  assert.equal(document.querySelectorAll('.report-row').length, 1);
  assert.match(document.querySelector('.report-row')!.textContent!, /Freight/);
});

test('A2 new report, shortcuts and width/collapse survive remount', async t => {
  const ui = await setup(t);
  await ui.click('New report'); await ui.key(window, 'O', { ctrlKey: true, shiftKey: true });
  assert.deepEqual(ui.navigations, ['/', '/']);
  const split = document.querySelector('[aria-label="Resize sidebar"]')!;
  await ui.key(split, 'ArrowRight');
  await ui.key(window, 'b', { metaKey: true });
  assert.equal(document.querySelector('.app-shell')?.getAttribute('data-sidebar-collapsed'), 'true');
  assert.equal(document.querySelector('[aria-label="Resize sidebar"]')?.getAttribute('aria-valuenow'), '56');
  assert.deepEqual(JSON.parse(window.localStorage.getItem('railway.sidebar')!), { width: 280, collapsed: true });
  await ui.remount();
  assert.equal(document.querySelector('[aria-label="Resize sidebar"]')?.getAttribute('aria-valuenow'), '56');
  await ui.key(window, 'b', { ctrlKey: true });
  assert.equal(document.querySelector('[aria-label="Resize sidebar"]')?.getAttribute('aria-valuenow'), '280');
});

test('A2 denied storage uses defaults and still allows collapse', async t => {
  const ui = await setup(t, { blockedStorage: true });
  assert.equal(document.querySelector('[aria-label="Resize sidebar"]')?.getAttribute('aria-valuenow'), '264');
  await ui.click('Collapse sidebar'); await ui.click('Expand sidebar');
  assert.equal(document.querySelector('[aria-label="Resize sidebar"]')?.getAttribute('aria-valuenow'), '264');
});

test('A3 splitter supports arrows, Shift, bounds, Enter and double-click reset', async t => {
  const ui = await setup(t), split = document.querySelector('[aria-label="Resize sidebar"]')!;
  for (const [key, shiftKey, width] of [['ArrowRight', false, 280], ['ArrowLeft', true, 216], ['Home', false, 200], ['End', false, 360], ['Enter', false, 56], ['Enter', false, 360]] as const) {
    await ui.key(split, key, { shiftKey }); assert.equal(split.getAttribute('aria-valuenow'), String(width));
  }
  await act(async () => split.dispatchEvent(new ui.dom.window.MouseEvent('dblclick', { bubbles: true })));
  assert.equal(split.getAttribute('aria-valuenow'), '264');
});

test('A4 inline rename saves, cancels, retains failed draft and reuses retry identity; trash undo restores', async t => {
  const ui = await setup(t);
  await ui.click('Actions for Freight'); await ui.click('Rename');
  let field = await ui.input('Rename report', 'Discard this'); await ui.key(field, 'Escape');
  assert.match(document.body.textContent!, /Freight/); assert.equal(ui.requests.filter(r => r.method === 'PATCH').length, 0);
  await ui.click('Actions for Freight'); await ui.click('Rename');
  ui.failRename(true); field = await ui.input('Rename report', 'Freight comparison'); await ui.key(field, 'Enter');
  assert.equal(document.querySelector<HTMLInputElement>('input[aria-label="Rename report"]')?.value, 'Freight comparison');
  assert.match(document.body.textContent!, /could not be renamed/i);
  ui.failRename(false); await ui.key(field, 'Enter');
  assert.match(document.body.textContent!, /Freight comparison/);
  const writes = ui.requests.filter(r => r.method === 'PATCH');
  assert.equal(writes.length, 2); assert.deepEqual(writes[0].body, writes[1].body);
  assert.equal(writes[0].body.expected_head, 3);
  await ui.click('Actions for Freight comparison'); await ui.click('Move to trash');
  assert.match(document.querySelector('.shell-toast')!.textContent!, /Moved to trash/);
  await ui.click('Undo'); assert.ok(document.querySelector('a[href="/r/yesterday"]'));
  await ui.click('Actions for Freight comparison'); await ui.click('Move to trash'); await ui.click('Trash');
  await ui.click('Restore Freight comparison'); await ui.click('All reports');
  assert.ok(document.querySelector('a[href="/r/yesterday"]'));
});

test('A5 desktop conversation collapse restores remembered width; header reserves history slot', async t => {
  const ui = await setup(t, { workspace: true });
  const split = document.querySelector('[aria-label="Resize conversation panel"]')!;
  await ui.key(split, 'ArrowLeft');
  await ui.click('Close conversation');
  assert.equal(document.querySelector('.workspace-shell')?.getAttribute('data-chat-collapsed'), 'true');
  await ui.key(window, 'j', { ctrlKey: true });
  assert.equal(document.querySelector('.workspace-shell')?.getAttribute('data-chat-collapsed'), 'false');
  assert.equal(document.querySelector('[aria-label="Resize conversation panel"]')?.getAttribute('aria-valuenow'), '416');
  assert.deepEqual(JSON.parse(window.localStorage.getItem('railway.chat')!), { width: 416, collapsed: false });
  assert.ok(document.querySelector('.report-header h1 + [data-slot="history"] + .save-state'));
  assert.equal(document.querySelectorAll('.report-header img').length, 0);
});

test('A6 sidebar failure retries independently while the open report stays usable', async t => {
  const ui = await setup(t, { failed: true });
  assert.match(document.body.textContent!, /Reports could not be loaded/);
  await ui.click('Open report still works'); ui.failList(false); await ui.click('Retry');
  assert.ok(document.querySelector('a[href="/r/current"]'));
  assert.doesNotMatch(document.body.textContent!, /Reports could not be loaded/);
});

test('empty report list offers a first question without hiding the shell', async t => {
  const ui = await setup(t, { items: [] });
  assert.match(document.body.textContent!, /No reports yet. Ask your first question./);
  await ui.click('New report'); assert.deepEqual(ui.navigations, ['/']);
});
