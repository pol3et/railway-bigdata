// Phase 3 polish: the layout save state stays quiet when there is no layout store.
import React from 'react';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { renderToStaticMarkup } from 'react-dom/server';
import { JSDOM } from 'jsdom';
import { createBoardStore } from '../store';
import { Workspace } from '../Workspace';

test('without a layout store the header says so quietly, not as an alarm', () => {
  const store = createBoardStore({ reportId: 'no-layout-store' });
  const markup = renderToStaticMarkup(<Workspace store={store} />);
  const state = new JSDOM(markup).window.document.querySelector('.save-state')!;
  assert.doesNotMatch(markup, /Layout storage unavailable/);
  assert.equal(state.getAttribute('data-state'), 'unavailable');
  assert.equal(state.getAttribute('role'), 'status');
  assert.equal(state.textContent, "Layout won't be saved in this browser", 'the words stay readable to assistive technology');
});

test('a saved layout still shows its plain state', () => {
  const store = createBoardStore({ reportId: 'saved', layoutRepository: { load: async () => null, save: async () => ({ version: 1 }) } as never });
  const markup = renderToStaticMarkup(<Workspace store={store} />);
  const state = new JSDOM(markup).window.document.querySelector('.save-state')!;
  assert.equal(state.getAttribute('data-state'), 'saved');
  assert.equal(state.textContent, 'Saved');
});
