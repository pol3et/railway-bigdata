import './__tests__/dom';
import React from 'react';
import test from 'node:test';
import assert from 'node:assert/strict';
import {renderToStaticMarkup} from 'react-dom/server';
import {RunReceipt, approvalMessage} from './RunReceipt';

for(const [status,applied,version,text] of [
 ['rejected',false,null,'Change rejected — the saved chart is unchanged'],
 ['accepted',true,2,'Change applied — version 2'],
 ['accepted',false,null,'Change accepted — application has not completed'],
 ['expired',false,null,'Change expired — the saved chart is unchanged'],
] as const){
 test(`saved ${status} receipt resolves the waiting state`,()=>{
  assert.equal(approvalMessage({status,applied,version}),text);
 });
}
test('per-answer label shows actual ledger model and summed settled/reserved cost',()=>{
 const html=renderToStaticMarkup(<RunReceipt calls={[
  {model_id:'fixture-hosted-model',profile:'hosted',settled_micro_usd:123,reserved_micro_usd:0},
  {model_id:'fixture-hosted-model',profile:'hosted',settled_micro_usd:null,reserved_micro_usd:200},
 ]}/>);
 assert.match(html,/fixture-hosted-model/);assert.match(html,/\$0.000323/);assert.match(html,/reserved/);
});
test('scripted receipts never imply a real model call',()=>{
 const html=renderToStaticMarkup(<RunReceipt calls={[{model_id:'scripted-test',profile:'scripted',settled_micro_usd:0,reserved_micro_usd:0}]}/>);
 assert.match(html,/Scripted model · no real model call/);assert.doesNotMatch(html,/\$0/);
});
