import React, { act } from 'react';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRoot } from 'react-dom/client';
import { renderToStaticMarkup } from 'react-dom/server';
import { JSDOM } from 'jsdom';
import { WorkingLine, type WorkingStep } from '../../design/WorkingLine';

test('empty work has no invented stations or progress', () => {
  assert.equal(renderToStaticMarkup(<WorkingLine steps={[]} />), '');
});

test('stations reflect supplied steps and never advance without a new event', async () => {
  const dom = new JSDOM('<div id="root"></div>', {pretendToBeVisual:true});
  Object.assign(globalThis, {window:dom.window,document:dom.window.document,IS_REACT_ACT_ENVIRONMENT:true});
  const root = createRoot(document.getElementById('root')!);
  const steps: WorkingStep[] = [{id:'lookup-7',label:'Looking up sources',status:'done'},
    {id:'read-9',label:'Reading the annual table',status:'running'}, {id:'cite-12',label:'Checking citations',status:'pending'}];
  try {
    await act(async () => root.render(<WorkingLine steps={steps} />));
    assert.equal(document.querySelectorAll('[data-station]').length, 3);
    assert.equal(document.querySelectorAll('[data-station][data-state=done]').length, 1);
    const runner = document.querySelector('.working-line-runner'); assert.ok(runner);
    assert.match(document.querySelector('.working-line-label')!.textContent!, /Reading the annual table/);
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 1600)); });
    assert.equal(document.querySelectorAll('[data-station][data-state=done]').length, 1, 'time cannot complete a step');
    await act(async () => root.render(<WorkingLine steps={[...steps]} />));
    assert.equal(document.querySelector('.working-line-runner'), runner, 'unrelated render does not replay the runner');
    await act(async () => root.render(<WorkingLine steps={steps.map(step => ({...step,status:'done'}))} />));
    assert.equal(document.querySelectorAll('[data-station][data-state=done]').length, 3);
    assert.equal(document.querySelector('.working-line-runner'), null);
  } finally { await act(async () => root.unmount()); dom.window.close(); }
});

test('failure stops at the supplied station with a cross and readable label', () => {
  const markup = renderToStaticMarkup(<WorkingLine steps={[{id:'one',label:'Read source',status:'done'},
    {id:'two',label:'Check values',status:'failed'}, {id:'three',label:'Cite',status:'pending'}]} />);
  const doc = new JSDOM(markup).window.document;
  assert.equal(doc.querySelectorAll('[data-station][data-state=failed]').length, 1);
  assert.ok(doc.querySelector('.working-line-cross'));
  assert.equal(doc.querySelector('.working-line-runner'), null);
  assert.match(doc.querySelector('.working-line-label')!.textContent!, /Stopped at: Check values/);
  assert.equal(doc.querySelectorAll('li').length, 3, 'every station has a textual equivalent');
});

test('one real step renders finite coordinates', () => {
  const markup = renderToStaticMarkup(<WorkingLine steps={[{id:'one',label:'Read',status:'running'}]} />);
  assert.doesNotMatch(markup, /NaN|Infinity/);
  assert.equal(new JSDOM(markup).window.document.querySelectorAll('[data-station]').length, 1);
  assert.ok(new JSDOM(markup).window.document.querySelector('.working-line-runner'),'the first running step also has a runner');
});
