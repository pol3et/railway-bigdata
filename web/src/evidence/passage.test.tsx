import test, {before} from 'node:test';
import assert from 'node:assert/strict';
import React, {act} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {JSDOM} from 'jsdom';

const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost'});
for(const key of ['window','document','HTMLElement','Element','Node','Event','MouseEvent','KeyboardEvent','CustomEvent','HTMLInputElement','MutationObserver','NodeFilter']){
 Object.defineProperty(globalThis,key,{configurable:true,value:(dom.window as any)[key]});
}
Object.defineProperty(globalThis,'getComputedStyle',{configurable:true,value:dom.window.getComputedStyle.bind(dom.window)});
(globalThis as any).IS_REACT_ACT_ENVIRONMENT=true;
let createRoot:typeof import('react-dom/client').createRoot;
let PassageView:typeof import('./PassageView').PassageView;
let pageUrl:typeof import('./PassageView').pageUrl;
before(async()=>{({createRoot}=await import('react-dom/client'));({PassageView,pageUrl}=await import('./PassageView'));});
const target={run_id:'00000000-0000-4000-8000-000000000001',evidence_id:'00000000-0000-4000-8000-000000000002',passage_id:'00000000-0000-4000-8000-000000000003',read_handle:'h_'+'a'.repeat(32),start:0,end:8};
const resolution:any={kind:'passage',source:{source_id:target.evidence_id,publisher_label:'Public body',title:'Audit',edition_ref:'edition'},artifact_sha:'a'.repeat(64),selector:{},quote_exact:'🚆 Cafe\u0301!',retention:'original_bytes',display:'full',strength:'text_layer_verified',known_from:'2026-11-15T00:00:00Z',stored_at:'2026-11-16T00:00:00Z',processed_at:'2026-11-16T01:00:00Z',publisher_url:'https://example.invalid/audit.pdf',viewer_payload:{kind:'document',locator:{page:3,page_size_pt:{width:600,height:800},boxes_pt:[[60,80,300,160]],boxes_norm:[[.1,.1,.5,.2]],char_offsets:{start:0,end:8},selector:{}},image_sha_view:'b'.repeat(64),image_sha_thumb:null}};
const entry={target,resolution};

test('server quote and normalized locator remain exact, unsafe markup stays text',()=>{
 const html=renderToStaticMarkup(<PassageView entry={{target,resolution:{...resolution,quote_exact:'<script>🚆 Cafe\u0301!</script>',publisher_url:'javascript:alert(1)'}}}/>);
 assert.ok(html.includes('&lt;script&gt;🚆 Café!&lt;/script&gt;'));assert.ok(!html.includes('href="javascript:'));
 const url=pageUrl(entry);assert.ok(url?.includes('/pages/3?'));assert.ok(url?.includes('read_handle='+target.read_handle));assert.ok(!url?.includes('bbox'));
});

test('P6 passage opens through a named button chip and dates use UTC words',()=>{
 const html=renderToStaticMarkup(<PassageView entry={entry}/>);
 assert.match(html,/class="chip passage-chip"/);assert.match(html,/Open page 3/);
 assert.match(html,/15 Nov 2026, 00:00 UTC/);assert.doesNotMatch(html,/2026-11-15T/);
 assert.match(html,/Technical details/);
});

test('news shows excerpt and link; generated/link-only policy hides quote and image',()=>{
 const news={...resolution,display:'excerpt',viewer_payload:{kind:'news',text:resolution.quote_exact,xpath:'/p',publisher_url:resolution.publisher_url}};
 const html=renderToStaticMarkup(<PassageView entry={{target,resolution:news}}/>);
 assert.ok(html.includes('🚆 Café!'));assert.ok(html.includes('At publisher'));assert.ok(!html.includes('Open stored page'));
 for(const change of [{strength:'generated'},{display:'link_only'}]){
  const denied=renderToStaticMarkup(<PassageView entry={{target,resolution:{...resolution,...change}}}/>);
  assert.ok(!denied.includes('🚆'));assert.ok(!denied.includes('Open stored page'));
 }
 const absent=renderToStaticMarkup(<PassageView entry={{target,resolution:{...resolution,viewer_payload:{kind:'unavailable',reason:'missing_original',regenerable:false}}}}/>);
 assert.ok(absent.includes('🚆 Café!'));assert.ok(absent.includes('unavailable'));
});

test('rapid target switch discards late image; Escape restores trigger focus',async()=>{
 const host=document.createElement('div');document.body.append(host);const root=createRoot(host);
 const pending:{signal:AbortSignal;resolve:(v:string)=>void}[]=[];
 const loader=(_url:string,signal:AbortSignal)=>new Promise<string>(resolve=>pending.push({signal,resolve}));
 await act(async()=>root.render(<PassageView entry={entry} loadImage={loader}/>));
 const opener=host.querySelector('button')!;opener.focus();await act(async()=>opener.click());
 assert.equal(document.querySelectorAll('[role="dialog"]').length,1);assert.equal(pending.length,1);
 const next={target:{...target,passage_id:'00000000-0000-4000-8000-000000000004'},resolution:{...resolution,quote_exact:'Second checked quote'}};
 await act(async()=>root.render(<PassageView entry={next} loadImage={loader}/>));
 assert.equal(pending[0].signal.aborted,true);assert.equal(pending.length,2);
 await act(async()=>pending[1].resolve('blob:second'));
 await act(async()=>pending[0].resolve('blob:stale'));
 assert.equal(document.querySelector('img')?.getAttribute('src'),'blob:second');
 assert.equal(document.querySelector('[aria-label="Highlighted passage"]')?.getAttribute('style')?.includes('left: 10%'),true);
 await act(async()=>document.dispatchEvent(new dom.window.KeyboardEvent('keydown',{key:'Escape',bubbles:true})));
 // Radix schedules focus restoration after the dialog unmounts.
 await act(async()=>{await new Promise(resolve=>setTimeout(resolve,0));});
 assert.equal(document.querySelectorAll('[role="dialog"]').length,0);
 assert.ok(document.activeElement===opener,'Escape must restore trigger focus');
 await act(async()=>opener.click());
 assert.equal(pending.length,3);
 assert.ok(document.querySelector('img')===null,'Reopening must not reuse a revoked blob URL');
 await act(async()=>pending[2].resolve('blob:reopened'));
 assert.equal(document.querySelector('img')?.getAttribute('src'),'blob:reopened');
 await act(async()=>root.unmount());host.remove();
});

test('image failure retains saved quote and publisher link',async()=>{
 const host=document.createElement('div');document.body.append(host);const root=createRoot(host);
 const loader=async()=>{throw new Error('private server text');};
 await act(async()=>root.render(<PassageView entry={entry} loadImage={loader}/>));
 await act(async()=>host.querySelector('button')!.click());
 assert.ok(document.body.textContent?.includes('Stored page unavailable'));
 assert.ok(document.body.textContent?.includes('🚆 Café!'));
 assert.ok(!document.body.textContent?.includes('private server text'));
 await act(async()=>root.unmount());host.remove();
});
