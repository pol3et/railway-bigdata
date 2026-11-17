import assert from 'node:assert/strict';
import { test } from 'node:test';
import React, { act } from 'react';
import { JSDOM } from 'jsdom';

test('start and chat submit with Enter while preserving Shift, IME, empty and pending guards', async () => {
  const dom = new JSDOM('<div id="root"></div>', {url: 'http://localhost'});
  const saved = Object.getOwnPropertyDescriptors(globalThis);
  Object.assign(globalThis, {window: dom.window, document: dom.window.document, HTMLElement: dom.window.HTMLElement,
    IS_REACT_ACT_ENVIRONMENT: true, fetch: async () => ({ok: true, json: async () => ({examples: []})})});
  const { createRoot } = await import('react-dom/client');
  const { Start } = await import('../../conversation/Start');
  const { Composer } = await import('../../conversation/Composer');
  const { WorkspaceProvider } = await import('../WorkspaceProvider');
  const { createBoardStore } = await import('../store');
  const root = createRoot(document.getElementById('root')!);
  try {
    for (const mode of ['start', 'chat'] as const) {
      const calls: string[] = [];
      let finish!: () => void;
      const send = (text: string) => { calls.push(text); return new Promise<string>(resolve => { finish = () => resolve('report'); }); };
      const render = (online = true) => mode === 'start'
        ? <WorkspaceProvider value={online ? {startReport: send} as never : null}><Start/></WorkspaceProvider>
        : <Composer store={createBoardStore({reportId: 'r'})} onSend={online ? request => send(request.text).then(() => {}) : undefined}/>;
      await act(async () => root.render(render()));
      const input = document.querySelector('textarea')!;
      const fill = async (value: string) => { await act(async () => {
        Object.getOwnPropertyDescriptor(dom.window.HTMLTextAreaElement.prototype, 'value')!.set!.call(input, value);
        input.dispatchEvent(new dom.window.Event('input', {bubbles: true}));
      }); };
      const key = async (options: KeyboardEventInit = {}) => {
        const event = new dom.window.KeyboardEvent('keydown', {key: 'Enter', code: 'Enter', bubbles: true, cancelable: true, ...options});
        await act(async () => { input.dispatchEvent(event); });
        return event;
      };
      await key();
      await fill('   '); await key();
      assert.equal(calls.length, 0, `${mode}: empty stays unsent`);
      await fill('Compare railways');
      assert.equal((await key({shiftKey: true})).defaultPrevented, false, `${mode}: Shift+Enter keeps native newline`);
      assert.equal((await key({isComposing: true})).defaultPrevented, false);
      await key({keyCode: 229});
      assert.equal(calls.length, 0, `${mode}: composition stays unsent`);
      await key();
      assert.deepEqual(calls, ['Compare railways'], `${mode}: Enter submits`);
      await key();
      assert.equal(calls.length, 1, `${mode}: pending cannot submit twice`);
      assert.equal(document.querySelector<HTMLButtonElement>('button[type="submit"]')!.disabled, true);
      // Unmount before resolving Start so this test never navigates.
      if (mode === 'chat') await act(async () => finish());
      await act(async () => root.render(null));
      await act(async () => root.render(render(false)));
      const offline = document.querySelector('textarea')!;
      await act(async () => {
        Object.getOwnPropertyDescriptor(dom.window.HTMLTextAreaElement.prototype, 'value')!.set!.call(offline, 'Offline question');
        offline.dispatchEvent(new dom.window.Event('input', {bubbles: true}));
      });
      await act(async () => offline.dispatchEvent(new dom.window.KeyboardEvent('keydown', {key: 'Enter', bubbles: true})));
      assert.equal(calls.length, 1, `${mode}: offline cannot submit`);
      await act(async () => root.render(null));
      await act(async () => root.render(render()));
      const arrowInput = document.querySelector('textarea')!;
      await act(async () => {
        Object.getOwnPropertyDescriptor(dom.window.HTMLTextAreaElement.prototype, 'value')!.set!.call(arrowInput, 'Arrow question');
        arrowInput.dispatchEvent(new dom.window.Event('input', {bubbles: true}));
      });
      await act(async () => document.querySelector<HTMLButtonElement>('button[type="submit"]')!.click());
      assert.deepEqual(calls, ['Compare railways', 'Arrow question'], `${mode}: arrow still submits`);
      await act(async () => root.render(null));
    }
  } finally {
    await act(async () => root.unmount()); dom.window.close();
    for (const key of ['window', 'document', 'HTMLElement', 'IS_REACT_ACT_ENVIRONMENT', 'fetch']) {
      if (saved[key]) Object.defineProperty(globalThis, key, saved[key]); else Reflect.deleteProperty(globalThis, key);
    }
  }
});
