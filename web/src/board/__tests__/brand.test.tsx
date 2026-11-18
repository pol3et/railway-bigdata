import React from 'react';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { renderToStaticMarkup } from 'react-dom/server';
import { JSDOM } from 'jsdom';
import { readFileSync } from 'node:fs';
import { Start } from '../../conversation/Start';
import { Workspace } from '../Workspace';
import { createBoardStore } from '../store';

test('the home link displays the served lockup with an accessible name', () => {
  const doc = new JSDOM(renderToStaticMarkup(<Start />)).window.document;
  const home = doc.querySelector('a[aria-label="Railway home"]')!;
  assert.ok(home.querySelector('img[src="/lockup.svg"]'));
  assert.equal(home.textContent, '', 'old text and R tile do not compete with the wordmark');
});

test('report branding uses the mark and lockup, with no uppercase eyebrow', () => {
  const store = createBoardStore({reportId:'brand'});
  const doc = new JSDOM(renderToStaticMarkup(<Workspace store={store} />)).window.document;
  assert.ok(doc.querySelector('.rail-logo img[src="/mark.svg"]'));
  assert.ok(doc.querySelector('.report-header img[src="/lockup.svg"]'));
  assert.doesNotMatch(doc.body.textContent!, /RAILWAY \/ REPORT/);
  store.dispose();
});

test('SVG app icon and public favicon serve the same self-contained artwork', () => {
  const publicIcon = readFileSync(new URL('../../../public/favicon.svg',import.meta.url),'utf8');
  const appIcon = readFileSync(new URL('../../../app/icon.svg',import.meta.url),'utf8');
  assert.equal(appIcon, publicIcon);
  const svg = new JSDOM(publicIcon,{contentType:'image/svg+xml'}).window.document;
  assert.equal(svg.documentElement.getAttribute('viewBox'),'0 0 32 32');
  assert.equal(svg.querySelector('image, script'),null, 'icon needs no remote asset');
});
