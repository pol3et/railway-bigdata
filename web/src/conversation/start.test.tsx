import './__tests__/dom';
import React, { act, StrictMode } from 'react';
import test from 'node:test';
import assert from 'node:assert/strict';
import { JSDOM } from 'jsdom';
import { createRoot } from 'react-dom/client';
import { Start } from './Start';
import { WorkspaceProvider, type WorkspaceServices } from '../board/WorkspaceProvider';

const examples = [{ id:'compare', kind:'compare', skill:'statistics', text:'Compare Austria and Hungary from 2010 to 2014.', shows:'Two countries · Annual series' },
  { id:'web', kind:'web', skill:'explain-change', text:'Find sources explaining Austria’s freight decline in 2009.', shows:'Web search · Asks for consent' }];
async function mount(run:(host:HTMLElement, render:(key?:string)=>Promise<void>, sent:string[])=>Promise<void>, options:{reduced?:boolean; storageDenied?:boolean; fail?:boolean}={}) {
  const dom = new JSDOM('<div id="root"></div>', { url:'https://start.test', pretendToBeVisual:true });
  const saved = Object.getOwnPropertyDescriptors(globalThis), sent:string[]=[];
  Object.defineProperty(dom.window, 'matchMedia', { value:() => ({ matches:!!options.reduced, addEventListener(){}, removeEventListener(){} }) });
  if(options.storageDenied) Object.defineProperty(dom.window, 'sessionStorage', { get(){throw new Error('Denied');} });
  const globals = { window:dom.window, document:dom.window.document, HTMLElement:dom.window.HTMLElement, Element:dom.window.Element,
    IS_REACT_ACT_ENVIRONMENT:true, fetch:async()=>{if(options.fail)throw new Error('Offline');return {ok:true,json:async()=>({examples})};} };
  Object.assign(globalThis, globals);
  const host=document.getElementById('root')!, root=createRoot(host);
  const services={startReport:async(q:string)=>{sent.push(q);return 'report';}} as WorkspaceServices;
  const render=async(key='first')=>{await act(async()=>root.render(<StrictMode><WorkspaceProvider value={services}><Start key={key}/></WorkspaceProvider></StrictMode>));};
  try { await render(); await run(host,render,sent); }
  finally { await act(async()=>root.unmount());dom.window.close();for(const key of Object.keys(globals)){if(saved[key])Object.defineProperty(globalThis,key,saved[key]);else Reflect.deleteProperty(globalThis,key);} }
}

test('Start uses the lockup and decorative signature, without the old hero copy', async()=>mount(async host=>{
  assert.ok(host.querySelector('img[alt="Railway"][src="/lockup.svg"]'));
  assert.ok(host.querySelector('svg.start-signature[aria-hidden="true"]'));
  assert.equal(host.querySelector('.eyebrow'),null);
  assert.doesNotMatch(host.textContent!,/A QUESTION|Ask about Europe|Explore loaded|Sources stay attached/);
}));
test('Signature plays once under StrictMode and stays static on return in the same session',async()=>mount(async(host,render)=>{
  const signature=()=>host.querySelector('.start-signature')!;
  assert.equal(signature().getAttribute('data-play'),'true');
  await render();assert.equal(signature().getAttribute('data-play'),'true');
  await render('return');assert.equal(signature().getAttribute('data-play'),'false');
}));
test('Reduced motion renders the finished signature and consumes the session visit',async()=>mount(async(host,render)=>{
  assert.equal(host.querySelector('.start-signature')?.getAttribute('data-play'),'false');
  await render('return');assert.equal(host.querySelector('.start-signature')?.getAttribute('data-play'),'false');
},{reduced:true}));
test('Blocked session storage uses a static signature',async()=>mount(async host=>{
  assert.equal(host.querySelector('.start-signature')?.getAttribute('data-play'),'false');
},{storageDenied:true}));
test('Kind-labelled examples fill and focus the composer without sending',async()=>mount(async(host,_render,sent)=>{
  const cards=host.querySelectorAll<HTMLButtonElement>('.example-questions button');assert.equal(cards.length,2);
  assert.match(cards[0].textContent!,/Compare/);assert.match(cards[1].textContent!,/consent/);
  await act(async()=>cards[1].click());
  const composer=host.querySelector('textarea')!;
  assert.equal(composer.value,examples[1].text);assert.equal(document.activeElement,composer);assert.equal(sent.length,0);
}));
test('Unavailable capabilities keep the composer usable and show no invented examples',async()=>mount(async host=>{
  assert.ok(host.querySelector('textarea'));assert.equal(host.querySelectorAll('.example-questions button').length,0);
},{fail:true}));
