import assert from 'node:assert/strict';
import test from 'node:test';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {readFileSync} from 'node:fs';
import {ApprovalCard} from './Approvals';
import type {SavedWorkApproval} from '../generated/contracts';

const fixture = JSON.parse(readFileSync('../contracts/examples/manifest.json', 'utf8')).examples
  .find((e: {name: string}) => e.name === 'approval-pending-synthetic').instance as SavedWorkApproval;

test('approval shows both previews and effects without accepting during render', () => {
  let calls = 0;
  const html = renderToStaticMarkup(<ApprovalCard proposal={fixture} onDecision={() => calls++}/>);
  assert.match(html, /Your approval is needed/);
  assert.match(html, /Before/);
  assert.match(html, /After acceptance/);
  assert.match(html, /Accept creates a new saved version/);
  assert.match(html, /Reject keeps the current chart/);
  assert.match(html, /Unanswered proposals expire/);
  assert.equal(calls, 0);
});

for (const status of ['rejected', 'expired'] as const) {
  test(`${status} proposal offers no execution controls`, () => {
    const html = renderToStaticMarkup(<ApprovalCard proposal={{...fixture, status}} onDecision={() => assert.fail('no decision')}/>);
    assert.match(html, /No change was applied/);
    assert.doesNotMatch(html, /<button/);
  });
}


test('approval previews use each chart display precision without changing exact values', () => {
  const proposal = structuredClone(fixture);
  proposal.preview.before.view.slots.decimals = 2;
  proposal.preview.after.view.slots.decimals = 1;
  const beforeField = proposal.preview.before.view.slots.y ?? proposal.preview.before.view.slots.value ?? 'value';
  const afterField = proposal.preview.after.view.slots.y ?? proposal.preview.after.view.slots.value ?? 'value';
  proposal.preview.before_rows = [{row_id: 'before', values: {[beforeField]: '1234.56789'}, cells: {}, evidence_ids: []}];
  proposal.preview.rows = [{row_id: 'after', values: {[afterField]: '101.437344832092'}, cells: {}, evidence_ids: []}];
  const original = JSON.stringify(proposal);
  const html = renderToStaticMarkup(<ApprovalCard proposal={proposal} onDecision={() => assert.fail('no decision')}/>);
  assert.match(html, /title="1234.56789">1,234.57<\/td>/);
  assert.match(html, /title="101.437344832092">101.4<\/td>/);
  assert.equal(JSON.stringify(proposal), original);
});


test('approval names the complete series and period scope beyond sampled values', () => {
  const proposal = structuredClone(fixture);
  Object.assign(proposal.preview, {
    before_scope: {series: ['CZ', 'DE'], period_from: '2015', period_to: '2019'},
    after_scope: {series: ['CZ', 'AT'], period_from: '2017', period_to: '2018'},
  });
  const html = renderToStaticMarkup(<ApprovalCard proposal={proposal} onDecision={() => assert.fail('render cannot decide')}/>);
  assert.match(html, /CZ, DE/);
  assert.match(html, /CZ, AT/);
  assert.match(html, /2015 to 2019/);
  assert.match(html, /2017 to 2018/);
});
