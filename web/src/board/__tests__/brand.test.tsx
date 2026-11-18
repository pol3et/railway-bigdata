import React from 'react';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { renderToStaticMarkup } from 'react-dom/server';
import { JSDOM } from 'jsdom';
import { readFileSync } from 'node:fs';
import { Start } from '../../conversation/Start';
import { Workspace } from '../Workspace';
import { createBoardStore } from '../store';
import { AppShellFrame } from '../../shell/AppShellFrame';

test('the home link displays the served lockup with an accessible name', () => {
  const doc = new JSDOM(renderToStaticMarkup(<AppShellFrame pathname="/" navigate={() => {}}><Start /></AppShellFrame>)).window.document;
  const home = doc.querySelector('a[aria-label="Railway home"]')!;
  assert.ok(home.querySelector('img[src="/lockup.svg"]'));
  assert.equal(home.textContent, '', 'old text and R tile do not compete with the wordmark');
});

test('report branding lives once in the sidebar, with no uppercase eyebrow', () => {
  const store = createBoardStore({reportId:'brand'});
  const doc = new JSDOM(renderToStaticMarkup(<AppShellFrame pathname="/r/brand" navigate={() => {}}><Workspace store={store} /></AppShellFrame>)).window.document;
  assert.ok(doc.querySelector('.sidebar-brand img[src="/lockup.svg"]'));
  assert.equal(doc.querySelectorAll('img[src="/lockup.svg"],img[src="/mark.svg"]').length, 1);
  assert.equal(doc.querySelectorAll('.report-header img,.navigation-rail').length, 0);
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
