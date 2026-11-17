import React from 'react';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { renderToStaticMarkup } from 'react-dom/server';
import { JSDOM } from 'jsdom';
import { Answer } from '../../conversation/cards/Answer';
import { answer } from './fixtures';

test('country codes in bound chips and series text use the shared display labels', () => {
  const data = answer();
  data.claims = [{ ...data.claims[0], id: 'e2-value:first' }];
  const doc = new JSDOM(renderToStaticMarkup(<Answer answer={data} display={{claims: [{claim_id: 'e2-value:first', segments: [
    {kind: 'text', text: 'AT · 2004'}, {kind: 'value', text: 'HU'}, {kind: 'value', text: 'XX'}, {kind: 'quote', text: 'AT'},
  ]}]}}/>)).window.document;
  assert.match(doc.body.textContent!, /Austria · 2004/);
  assert.deepEqual([...doc.querySelectorAll('.value-chip')].map(e => e.textContent), ['Hungary', 'XX', 'AT'], 'quoted publisher text remains exact');
});

test('explanation search details are collapsed and exact chip values remain available', () => {
  const data = answer();
  data.claims = [{ ...data.claims[0], id: 'e2-value:first' }];
  data.coverage = [{ scope: 'Held documents', state: 'not_observed', fetchCandidates: [],
    detail: 'We searched the reports and news we hold for Austria, rail freight, 2008–2010 (terms in English, German and Hungarian). None explains this change.\n\nSearch details:\nScope: AT, eurostat.rail_go_total.ths_t, THS_T. Search terms: Austria freight 2009; Österreich.' }];
  const dom = new JSDOM(renderToStaticMarkup(<Answer answer={data} display={{ claims: [{ claim_id: 'e2-value:first', segments: [
    { kind: 'value', text: '−18.7%', cell: { value: '-18.664407504585', unit_label: 'percent' } as any },
  ] }] }} />));
  const doc = dom.window.document;
  const details = doc.querySelector('details')!;
  assert.ok(details);
  assert.equal(details.open, false);
  assert.equal(details.querySelector('summary')?.textContent, 'Search details');
  assert.match(details.textContent!, /eurostat\.rail_go_total\.ths_t/);
  details.remove();
  assert.match(doc.body.textContent!, /None explains this change/);
  assert.doesNotMatch(doc.body.textContent!, /THS_T|Search terms:/);
  assert.match(doc.querySelector('.value-chip')?.getAttribute('title') ?? '', /-18\.664407504585/);
});
