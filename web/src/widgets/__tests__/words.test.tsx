import React from 'react';
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {renderToStaticMarkup} from 'react-dom/server';
import {JSDOM} from 'jsdom';
import {Value} from '../Value';
import type {CellView} from '../../generated/contracts';

const base:CellView={value:'12',display:'12',unit_label:'MIO_PKM',status:'observed',cell_flags:[],
  missing_reason:null,missing_detail:null,flags:[],uncertainty:null,value_origin:null,coverage:null,citations:[],derivation:null};
for(const [status,word] of [['provisional','Provisional'],['estimated_publisher','Publisher estimate'],['filled','Filled']] as const) {
  test(`${status} values spell out their qualification`,()=>{
    const doc=new JSDOM(renderToStaticMarkup(<Value cell={{...base,status}}/>)).window.document;
    assert.match(doc.body.textContent!,new RegExp(word));
    assert.doesNotMatch(doc.body.textContent!,/12[p ef]$/);
  });
}
test('break flag is a readable qualification next to the exact value',()=>{
  const doc=new JSDOM(renderToStaticMarkup(<Value cell={{...base,cell_flags:['break']}}/>)).window.document;
  assert.match(doc.body.textContent!,/Break in series/);
  assert.equal(doc.querySelector('.vw-value')!.getAttribute('data-exact'),'12');
});
