import assert from 'node:assert/strict';
import {test} from 'node:test';
import React, {act} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {createRoot} from 'react-dom/client';
import {JSDOM} from 'jsdom';
import {Tile} from '../Tile';
import {appendItem, constrain} from '../layout';
import {widget, source} from './fixtures';
import {createRendererHost} from '../../widgets/host';
import {Controls} from '../../widgets/Controls';
import packet from '../../../../tests/fixtures/VW/line.json';
import type {WidgetPart} from '../types';
import type {Selection,SelectionMarkKey} from '../../generated/contracts';

// Reuse the contract widget, VW values and existing evidence fixture. No new observations.
export function tileFixture(): WidgetPart {
  const value = widget();
  value.widgetId=packet.render_tables.main[0].values._vw_widget_id;
  value.version=packet.render_tables.main[0].values._vw_version;
  value.spec!.id=value.widgetId;value.spec!.version=value.version;
  value.spec!.view = structuredClone(packet.view) as NonNullable<WidgetPart['spec']>['view'];
  value.renderTables = structuredClone(packet.render_tables) as WidgetPart['renderTables'];
  value.cells = structuredClone(packet.cells) as WidgetPart['cells'];
  value.cells[0].citations = [{evidence_id:source.evidenceId, kind:source.kind, publisher:source.publisher,
    title:source.title, edition:source.editionRef, known_from:source.knownFrom, locator_summary:source.title, open_route:source.publisherUrl}];
  value.renderTables.main[0].evidence_ids = [source.evidenceId];
  return value;
}
const host = () => createRendererHost({onSelect(){}, onOpenMark(){}});

test('tile shows evidence facts as chips without raw URLs or source arrows', () => {
  const doc = new JSDOM(renderToStaticMarkup(<Tile entry={{current:tileFixture()}} rendererHost={host()}/>)).window.document;
  assert.doesNotMatch(doc.querySelector('article')!.textContent!, /https?:\/\/|source\s*↗/i);
  assert.equal(doc.querySelector('.tile-title')?.tagName, 'H2');
  const footer = doc.querySelector('.tile-footer')!;
  assert.match(footer.textContent!, /Public body/);
  assert.match(footer.textContent!, /Synthetic document/);
  assert.match(footer.textContent!, /2010–2012/);
  assert.doesNotMatch(footer.textContent!, /Built from|Version 1/);
  assert.ok(footer.querySelector('button[aria-label*="Public body"]'));
});

test('values begin collapsed while a separate screen-reader data table remains available', () => {
  const doc = new JSDOM(renderToStaticMarkup(<Tile entry={{current:tileFixture()}} rendererHost={host()}/>)).window.document;
  assert.equal(doc.querySelector('.vw-data-toggle')?.getAttribute('aria-expanded'), 'false');
  const table = doc.querySelector('.sr-only table');
  assert.ok(table, 'data is still available outside the collapsed panel');
  assert.equal(table.closest('[hidden]'), null);
  assert.equal(table.querySelectorAll('tbody tr').length, packet.render_tables.main.length);
  assert.ok(doc.querySelector('.vw-source svg'));
});

test('first result fills the board and preset minimums constrain resizing', () => {
  const value = tileFixture();
  assert.equal(appendItem([],value).width,12);
  for (const [preset, height] of [['line',5],['bar',5],['table',4],['key_number',2]] as const) {
    value.spec!.view.preset=preset; value.layoutHints.minRows=1;
    assert.equal(constrain({...appendItem([],value),height:1},value).height,height);
  }
});

test('view buttons commit once immediately and serialize pending changes', async () => {
  const dom = new JSDOM('<div id="root"></div>',{url:'http://localhost'});
  Object.assign(globalThis,{window:dom.window,document:dom.window.document,HTMLElement:dom.window.HTMLElement,IS_REACT_ACT_ENVIRONMENT:true});
  const root=createRoot(document.getElementById('root')!);const calls:unknown[]=[];
  let finish!:()=>void;
  try {
    await act(async()=>root.render(<Controls widgetId="w" version={3} preset="line" allowedPresets={['line','bar','table']}
      basePeriod="2010" basePeriods={['2010','2011']} onEdit={async action=>{calls.push(action);await new Promise<void>(r=>{finish=r;});}}/>));
    const button=document.querySelector<HTMLButtonElement>('button[aria-label="Bar"]');
    assert.ok(button, 'allowed views are segmented buttons');
    await act(async()=>{button.click();button.click();});
    assert.deepEqual(calls,[{widget_id:'w',base_version:3,kind:'view',preset:'bar',base_period:null}]);
    assert.equal(button.disabled,true);
    assert.ok(!Array.from(document.querySelectorAll('button')).some(b=>b.textContent==='Apply'));
    await act(async()=>finish());
    assert.equal(document.querySelector('[aria-label="Line"]')?.getAttribute('aria-pressed'),'true','wait for committed widget props');
  } finally {await act(async()=>root.unmount());dom.window.close();}
});

test('provenance groups repeated dataset citations and labels periods rather than category axes',()=>{
  const value=tileFixture();
  value.cells[1].citations=[{...value.cells[0].citations[0],evidence_id:source.evidenceId+'-second-row'}];
  value.spec!.view.slots.x='geo';
  const doc=new JSDOM(renderToStaticMarkup(<Tile entry={{current:value}} rendererHost={host()}/>)).window.document;
  assert.equal(doc.querySelectorAll('.tile-provenance strong').length,1,'one chip for the dataset, not one per cell');
  assert.match(doc.querySelector('.tile-footer')!.textContent!,/2010–2012/);
  assert.ok(doc.querySelector('.tile-chip')?.textContent?.includes(source.publisher));
  assert.ok(Array.from(doc.querySelectorAll('.tile-chip')).some(chip=>chip.textContent==='Stored 1 Jan 2026'));
});

test('an empty or unsupported chart does not offer a values panel it cannot open',()=>{
  for(const current of [widget(),tileFixture()]) {
    const rendererHost=current.renderTables.main.length?{supports:()=>false,render:()=>null}:host();
    const doc=new JSDOM(renderToStaticMarkup(<Tile entry={{current}} rendererHost={rendererHost}/>)).window.document;
    assert.equal(doc.querySelector('[aria-label^="Show values and sources"]'),null);
    assert.doesNotMatch(doc.querySelector('.tile-header')!.textContent!,/Show values and sources/);
  }
});

test('a provenance chip selects the cited cell with the displayed version and source row',()=>{
  const value=tileFixture(),selections:Selection[]=[],marks:SelectionMarkKey[]=[];
  const renderer=createRendererHost({onSelect:selection=>selections.push(selection),onOpenMark:mark=>marks.push(mark)});
  renderer.sourceAction!(value,source.evidenceId)!();
  assert.equal(selections[0].kind,'cell');
  assert.equal(selections[0].version,3);
  assert.deepEqual(selections[0].row_ids,['r0']);
  assert.deepEqual(marks,[{widget_id:value.widgetId,version:3,row_id:'r0',layer_id:'main',column:'value'}]);
  assert.equal(renderer.sourceAction!(value,'absent-evidence'),undefined);
});
