import React from 'react';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { renderToStaticMarkup } from 'react-dom/server';
import { JSDOM } from 'jsdom';
import { Interpretation } from '../../conversation/Interpretation';
import { Answer } from '../../conversation/cards/Answer';
import { answer } from './fixtures';
import type { Display } from '../../stream/types';

for (const prefix of ['', 'Understood as: ']) {
  test(`reading label occurs once for ${prefix ? 'legacy' : 'current'} saved readings`, () => {
    const html = renderToStaticMarkup(<Interpretation reportId="report" interpretation={{understood: {
      storedAskRef: {askId: 'ask', version: 1}, text: prefix + 'Rail passengers; Hungary; 2015 to 2020.',
      notApplied: [], focusClaimIds: [],
    }}}/>);
    const text = new JSDOM(html).window.document.body.textContent!;
    assert.equal(text.match(/Understood as:/g)?.length, 1);
    assert.match(text, /Rail passengers; Hungary; 2015 to 2020\./);
  });
}

test('suppressed gap is one plain explanation with all cells in expanded details', () => {
  const value = answer(); value.claims = []; value.verdicts = [];
  value.coverage = [{scope:'Rail passengers · Hungary',state:'partial',fetchCandidates:[],
    detail:"Eurostat withheld (suppressed) Hungary's Rail passengers values for 2015–2016, 2018.",
    gap:{version:'statistics-gap/1',metricId:'passengers',metricLabel:'Rail passengers',geo:'HU',
      bindingId:'eurostat-passengers',bindingVersionId:'v1',publisher:'Eurostat',frequency:'A',missingReason:'suppressed',
      ranges:[{from:'2015',to:'2016'},{from:'2018',to:'2018'}],
      cells:['2015','2016','2018'].map(period=>({period,field:'value',handle:'result',rowId:period,
        missingReason:'suppressed',missingDetail:'Withheld by publisher',cellFlags:[]}))}}] as typeof value.coverage;
  const doc = new JSDOM(renderToStaticMarkup(<Answer answer={value}/>)).window.document;
  assert.equal(doc.querySelectorAll('.coverage-list .status-note').length, 1);
  assert.doesNotMatch(doc.body.textContent!, /Searched; nothing matched/);
  assert.match(doc.querySelector('.coverage-list strong')!.textContent!, /Rail passengers.*Hungary/);
  const details=doc.querySelector('.coverage-list details')!;
  assert.ok(details, 'all missing cells remain inspectable');
  assert.equal(details.querySelectorAll('tbody tr').length, 3);
  assert.match(details.textContent!, /2015.*2016.*2018/);
  assert.match(details.textContent!, /suppressed/);
});

test('plain unit sentences keep raw codes and exact values in tooltips', () => {
  const value=answer(); value.verdicts=[]; value.limitations=[];
  const display: Display={claims:[{claim_id:'c1',segments:[{kind:'text',text:'Hungary: Rail passengers were '},
    {kind:'value',text:'1,234,567.8900',unit_code:'THS_PAS',cell:{value:'1234567.8900'} as never},
    {kind:'text',text:' thousand passengers.'}]}]};
  const doc=new JSDOM(renderToStaticMarkup(<Answer answer={value} display={display}/>)).window.document;
  assert.match(doc.querySelector('.claim-row')!.textContent!, /1,234,567\.8900 thousand passengers/);
  assert.doesNotMatch(doc.querySelector('.claim-row')!.textContent!, /THS_PAS/);
  assert.equal(doc.querySelector('.value-chip')!.getAttribute('title'),
    'Exact value: 1234567.8900 thousand passengers (THS_PAS)');
});

