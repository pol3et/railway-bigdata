import assert from 'node:assert/strict';
import {test} from 'node:test';
import {JSDOM} from 'jsdom';
import {readFileSync} from 'node:fs';
import {gunzipSync} from 'node:zlib';
import fixture from '../../../../tests/fixtures/VW/line.json';
import {specification} from '../adapter/vega';
import {themeTokens} from '../theme';
import type {ViewIR,ViewRenderTables} from '../../generated/contracts';

test('partial opacity compiles without a nominal-field warning and legend symbols fit the labels',async()=>{
  const {compile}=await import('vega-lite');
  const warnings:unknown[]=[];
  const spec=specification(fixture.view.ir as ViewIR,fixture.render_tables as ViewRenderTables,{}, {width:700,height:300});
  compile(spec as never,{logger:{warn:(...args:unknown[])=>warnings.push(args),info(){},debug(){},error(){},level(){return 0;}} as never});
  assert.deepEqual(warnings,[]);
  assert.ok(spec.config.legend.symbolSize <= 64);
});

test('four series get ink-coloured endpoint labels without bridging missing values',()=>{
  const ir=structuredClone(fixture.view.ir) as ViewIR, tables=structuredClone(fixture.render_tables) as ViewRenderTables;
  // Use the repo's retained Eurostat observations, including France's real nulls
  // and Belgium's earlier endpoint. No invented country/value combinations.
  const series=['AT','BE','DE','FR'];
  ir.scales.color!.domain=series;
  const csv=gunzipSync(readFileSync(new URL('../../../../tests/fixtures/TF/statistics/rail_pa_total.csv.gz',import.meta.url))).toString();
  const [header,...records]=csv.trim().split(/\r?\n/).map(line=>line.split(','));
  const observations=records.map(row=>Object.fromEntries(header.map((key,i)=>[key,row[i]])))
    .filter(row=>row.unit==='MIO_PKM'&&series.includes(row.geo)&&['2010','2011','2012'].includes(row.TIME_PERIOD));
  tables.bands=observations.map(observation=>{
    const row=structuredClone(fixture.render_tables.bands[0]),value=observation.OBS_VALUE||null;
    return {...row,row_id:`${observation.geo}:${observation.TIME_PERIOD}`,cells:{value:{...row.cells.value,value,
      value_status:value?'observed':null,missing_reason:value?null:'not_observed'}},values:{...row.values,
      geo:observation.geo,period:observation.TIME_PERIOD,value,_vw_x:observation.TIME_PERIOD,_vw_y:value,
      _vw_series:observation.geo,_vw_segment:observation.geo,_vw_display:value??'Not reported',
      _vw_status:value?'observed':null,_vw_missing:value?null:'not_observed'}};
  }) as ViewRenderTables['bands'];
  tables.main=structuredClone(tables.bands);
  const spec=specification(ir,tables,{ink:'#123456'}, {width:700,height:300});
  const labels=spec.layer.filter((l:any)=>l.mark.type==='text').flatMap((l:any)=>l.data.values);
  assert.deepEqual(labels.map((r:any)=>[r._vw_series,r._vw_x,r._vw_y]),[
    ['Austria','2012',11211],['Belgium','2011',10669],['Germany','2012',93918],['France','2012',91205]]);
  assert.ok(spec.layer.filter((l:any)=>l.mark.type==='text').every((l:any)=>l.encoding.color.value==='#123456'));
  const lines=spec.layer.filter((l:any)=>l.mark.type==='line');
  assert.ok(lines.every((l:any)=>l.mark.invalid==='break-paths-show-domains'));
  assert.ok(lines.some((l:any)=>l.data.values.some((r:any)=>r._vw_y===null)));
});

test('CSS palette slots flow through to the renderer in entity order',()=>{
  const dom=new JSDOM('<div id="chart" style="--series-1:#102030;--series-2:#405060;--series-3:#708090"></div>');
  const saved=globalThis.getComputedStyle;
  globalThis.getComputedStyle=dom.window.getComputedStyle.bind(dom.window);
  try {
    const tokens=themeTokens(dom.window.document.getElementById('chart')!);
    const spec=specification(fixture.view.ir as ViewIR,fixture.render_tables as ViewRenderTables,tokens,{width:700,height:300});
    const line=spec.layer.find((l:any)=>l.mark.type==='line');
    assert.deepEqual(line.encoding.color.scale.range.slice(0,3),['rgb(16, 32, 48)','rgb(64, 80, 96)','rgb(112, 128, 144)']);
  } finally {globalThis.getComputedStyle=saved;dom.window.close();}
});
