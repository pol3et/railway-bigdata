import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { readStream } from './transport';
import { Inspector, safeLink } from './Inspector';
import { Answer } from '../conversation/cards/Answer';

test('fragmented UTF-8 CRLF and duplicates retain external cursor', async () => {
  const part={type:'data-run',id:'r:one',data:{status:'completed'}};
  const bytes=new TextEncoder().encode('data: {"type":"start","messageId":"one"}\r\n\r\nid: 1\r\ndata: '+JSON.stringify({...part,data:{...part.data,label:'😀'}})+'\r\n\r\nid: 1\r\ndata: '+JSON.stringify(part)+'\r\n\r\ndata: [DONE]\r\n\r\n');
  const stream=new ReadableStream<Uint8Array>({start(c){for(const b of bytes)c.enqueue(new Uint8Array([b]));c.close();}});
  const seen: unknown[]=[];
  const cursor=await readStream(new Response(stream),0,async(part,seq)=>{seen.push({part,seq});});
  assert.equal(cursor,1);assert.equal(seen.length,1);assert.equal((seen[0] as any).part.seq,undefined);
});

test('cursor advances only after apply, out-of-order future part refuses',async()=>{
  const response=new Response('id: 2\ndata: {"type":"data-run","id":"r:x","data":{}}\n\n');
  await assert.rejects(readStream(response,0,async()=>{}),/sequence/i);
});

test('unsafe source links and publisher markup are inert',()=>{
  assert.equal(safeLink('javascript:alert(1)'),undefined);
  assert.equal(safeLink('https://example.org/'), 'https://example.org/');
  const html=renderToStaticMarkup(<Inspector data={{captures:[{publisher:'<img src=x onerror=alert(1)>',title:'Dataset',requested_uri:'javascript:alert(1)',observation:{value_num:'17'},record:{}}]}} onClose={()=>{}}/>);
  assert.ok(html.includes('&lt;img'));assert.ok(!html.includes('href="javascript:'));
});

test('answer renders checked server segments including code-point quote',()=>{
  const answer:any={status:'completed',claims:[{id:'c',text:'untrusted 999',valueRefs:[],quoteRefs:[],evidenceIds:[]}],verdicts:[],coverage:[],limitations:[],widgetRefs:[],nextActions:[]};
  const display:any={claims:[{claim_id:'c',segments:[{kind:'text',text:'Change '},{kind:'value',text:'1718',evidence_ids:['e']},{kind:'quote',text:'😀B',evidence_ids:['e']}]}]};
  const html=renderToStaticMarkup(<Answer answer={answer} display={display} onEvidence={()=>{}}/>);
  assert.ok(html.includes('1718'));assert.ok(html.includes('😀B'));assert.ok(!html.includes('999'));assert.ok(html.includes('<button'));
});

test('SDK 6 accepts start metadata data parts and finish',async()=>{
  const {readUIMessageStream}=await import('ai');
  const chunks:any[]=[{type:'start',messageId:'run',messageMetadata:{runId:'run'}},
    {type:'data-run',id:'r:run',data:{status:'completed'}},{type:'finish'}];
  const stream=new ReadableStream<any>({start(c){chunks.forEach(x=>c.enqueue(x));c.close();}});
  const messages=[];for await(const message of readUIMessageStream({stream,terminateOnError:true}))messages.push(message);
  assert.equal(messages.at(-1)?.id,'run');assert.deepEqual(messages.at(-1)?.metadata,{runId:'run'});
  assert.equal(messages.at(-1)?.parts[0].type,'data-run');
});

test('scripted model mode is visible in the shell',async()=>{
  const {ModelNotice}=await import('./Provider');
  const html=renderToStaticMarkup(<ModelNotice text="Scripted model · no real model call"/>);
  assert.ok(html.includes('Scripted model'));assert.ok(html.includes('role="status"'));
  assert.equal(renderToStaticMarkup(<ModelNotice text=""/>),'');
});
