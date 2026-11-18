import {test} from 'node:test';
import assert from 'node:assert/strict';
import {JSDOM} from 'jsdom';
import * as adapter from '../adapter/vega';
import fixture from '../../../../tests/fixtures/VW/line.json';

async function chart(reduced=false, gaps=false, morph=true) {
  const dom=new JSDOM('<div id="chart"></div>',{pretendToBeVisual:true});
  // jsdom has no canvas. Use Vega's own SVG text fallback here; Chromium checks
  // real font metrics in the browser proof.
  dom.window.HTMLCanvasElement.prototype.getContext=(()=>null) as any;
  Object.assign(globalThis,{window:dom.window,document:dom.window.document,HTMLElement:dom.window.HTMLElement,SVGElement:dom.window.SVGElement});
  Object.assign(dom.window,{matchMedia:()=>({matches:reduced,addEventListener(){},removeEventListener(){}})});
  Object.assign(dom.window.CSS,{supports:()=>morph});
  const calls:{id:string;frames:any;options:any;cancelled:boolean;node:Element}[]=[];
  dom.window.Element.prototype.animate=function(frames:any,options:any){
    const call={id:options.id,frames,options,cancelled:false,node:this};calls.push(call);
    return {cancel(){call.cancelled=true;},finished:new Promise(()=>{})} as any;
  };
  const box=document.getElementById('chart')!;
  box.style.cssText='--motion-draw:640ms;--motion-quick:140ms;--motion-stagger:60ms;--ease-track:linear;--ease-out:ease-out;--accent:#0b6e66';
  const tables=structuredClone(fixture.render_tables) as any;
  if(gaps){
    const missing=tables.main[1];
    missing.values.value=null;missing.values._vw_y=null;missing.values._vw_status=null;missing.values._vw_missing='not_observed';
    tables.gaps=[structuredClone(missing)];tables.bands=[];
  }
  const before=JSON.stringify(tables);
  const handle=await adapter.render(fixture.view.ir as any,tables,{},box,{width:500,height:260});
  assert.equal(JSON.stringify(tables),before,'rendering never invents or rewrites values');
  return {dom,handle,calls};
}

test('signature draws once per widget session and never on reopen or duplicate arrival',async()=>{
  const {dom,handle,calls}=await chart();
  try {
    const animate=(adapter as any).animateArrival;
    assert.equal(typeof animate,'function','post-render arrival hook exists');
    const stop=animate(handle,{widgetId:'one',live:true});
    assert.ok(calls.some(c=>c.id==='line-to-chart'),'live first chart draws');
    const count=calls.length;
    animate(handle,{widgetId:'one',live:true});
    animate(handle,{widgetId:'saved',live:false});
    animate(handle,{widgetId:'saved',live:true});
    assert.equal(calls.length,count,'duplicates and hydrated ids cannot replay');
    stop(); assert.ok(calls.every(c=>c.cancelled),'cleanup cancels all signature work');
    animate(handle,{widgetId:'two',live:true});assert.ok(calls.length>count,'another widget may draw');
  } finally {adapter.dispose(handle);dom.window.close();}
});

test('reduced motion consumes arrival without starting JS animation',async()=>{
  const {dom,handle,calls}=await chart(true);
  try {
    const animate=(adapter as any).animateArrival;assert.equal(typeof animate,'function');
    animate(handle,{widgetId:'reduced',live:true});assert.equal(calls.length,0);
    Object.assign(dom.window,{matchMedia:()=>({matches:false})});
    animate(handle,{widgetId:'reduced',live:true});assert.equal(calls.length,0,'enabling motion later never replays');
  } finally {adapter.dispose(handle);dom.window.close();}
});

test('draw fallback advances segments in period order rather than as disconnected simultaneous fragments',async()=>{
  const {dom,handle,calls}=await chart(false,false,false);
  try {
    adapter.animateArrival(handle,{widgetId:'ordered',live:true});
    const segments=calls.filter(c=>c.frames.some((f:any)=>f.strokeDashoffset!==undefined));
    assert.ok(segments.length>=2);
    const later=segments.at(-1)!;
    assert.ok(later.frames.some((f:any)=>f.offset>0&&f.strokeDashoffset===1),'later segment waits for the shared draw head');
    const first=segments[0];
    assert.ok(first.frames.some((f:any)=>f.offset<1&&f.strokeDashoffset===0),'first segment completes before later periods');
  } finally {adapter.dispose(handle);dom.window.close();}
});

test('missing intervals are dashed during and after the signature without inventing values',async()=>{
  const {dom,handle,calls}=await chart(false,true,false);
  try {
    const gap=handle.container.querySelector<SVGPathElement>('[data-gap-segment]');
    assert.ok(gap,'an internal gap connects only its observed endpoint pixels');
    assert.equal(gap.getAttribute('stroke-dasharray'),'4 4');
    const stop=adapter.animateArrival(handle,{widgetId:'gaps',live:true});
    assert.ok(calls.some(c=>c.node===gap&&c.frames.some((f:any)=>f.clipPath)),'gap joins the draw timeline');
    assert.equal(gap.getAttribute('stroke-dasharray'),'4 4');
    assert.equal(gap.style.strokeDasharray,'','dash pattern is not overwritten by solid-line drawing');
    stop(); assert.equal(gap.getAttribute('stroke-dasharray'),'4 4');
    assert.equal(handle.container.querySelectorAll('[data-row-id]').length,3,'only the supplied observed and missing rows remain selectable');
  } finally {adapter.dispose(handle);dom.window.close();}
});

test('a supported morph keeps the entire first track and its missing dash pattern visible',async()=>{
  const {dom,handle,calls}=await chart(false,true,true);
  try {
    const gap=handle.container.querySelector<SVGPathElement>('[data-gap-segment]')!;
    adapter.animateArrival(handle,{widgetId:'morph-gap',live:true});
    assert.ok(calls.some(c=>c.node===gap&&c.frames.some((f:any)=>f.d)));
    assert.ok(calls.filter(c=>c.node===gap).every(c=>c.frames.every((f:any)=>f.strokeDashoffset===undefined&&f.clipPath===undefined)));
    assert.equal(gap.getAttribute('stroke-dasharray'),'4 4');
  } finally {adapter.dispose(handle);dom.window.close();}
});
