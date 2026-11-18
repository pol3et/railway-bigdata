import test from 'node:test';
import assert from 'node:assert/strict';
import React, {act} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {JSDOM} from 'jsdom';
import {createRoot} from 'react-dom/client';
import {createBoardStore} from '../board/store';
import {Dock} from '../conversation/Dock';
import {createServices} from './services';
import {readStream} from './transport';
import {action, wireAction, alternative, question, parts, display, snapshot, reportId, runId, conversationId} from './agentic-fixtures';

function board() {
  const store = createBoardStore({reportId});
  for (const part of parts()) store.getState().applyPart(part, runId);
  return store;
}
async function mounted(run: (host: HTMLElement, render: (element: React.ReactNode) => Promise<void>) => Promise<void>) {
  const dom = new JSDOM('<div id="root"></div>', {url: 'http://localhost'});
  const saved = Object.getOwnPropertyDescriptors(globalThis);
  Object.assign(globalThis, {window: dom.window, document: dom.window.document, HTMLElement: dom.window.HTMLElement, IS_REACT_ACT_ENVIRONMENT: true});
  const host = document.getElementById('root')!;
  const root = createRoot(host);
  try {await run(host, async element => {await act(async () => root.render(element));});}
  finally {
    await act(async () => root.unmount()); dom.window.close();
    for (const key of ['window', 'document', 'HTMLElement', 'IS_REACT_ACT_ENVIRONMENT']) {
      if (saved[key]) Object.defineProperty(globalThis, key, saved[key]); else Reflect.deleteProperty(globalThis, key);
    }
  }
}
function button(host: HTMLElement, label: string) {
  const hit = [...host.querySelectorAll('button')].find(b => b.textContent?.includes(label));
  assert.ok(hit, `button ${label} is available`); return hit;
}

test('merged Dock keeps interpretation chips and explicit web actions on the same answer', async () => {
  const store = board();
  const answerPart = Object.values(store.getState().parts).find(part => part.type === 'data-answer')!;
  assert.equal(answerPart.type, 'data-answer');
  if (answerPart.type !== 'data-answer') throw new Error('Fixture answer missing');
  store.getState().applyPart({...answerPart, data: {...answerPart.data,
    nextActions: [{kind: 'search_web', label: 'Search the web', ref: 'offer'}]}} as never, runId);
  const searches: unknown[] = [], patches: unknown[] = [];
  await mounted(async (host, render) => {
    await render(<Dock store={store} displayFor={() => display}
      onApplyAskPatch={async req => {patches.push(req);}}
      onReadWebSearch={async (report, offer) => {
        assert.equal(report, reportId); assert.equal(offer, 'offer');
        return {offer: {offer_version: 1}, attempts: [], keeps: [],
          budget: {session_remaining: 3, campaign_remaining: 50}, availability: 'available'} as never;
      }}
      onWebSearch={async (report, offer, version) => {
        searches.push({report, offer, version});
        return {attempt_id: 'attempt', status: 'empty', leads: [], error: null,
          usage: {reported_credits: 2, usage_known: true, reserved_credits: 2}} as never;
      }}/>
    );
    assert.match(host.textContent!, /Understood as/);
    assert.equal(searches.length, 0);
    await act(async () => button(host, 'EU members only').click());
    assert.deepEqual(patches, [{reportId, action}]);
    await act(async () => button(host, 'Search the web').click());
    assert.equal(searches.length, 0, 'opening the saved offer only reads consent details');
    await act(async () => button(host.querySelector<HTMLElement>('.web-search-panel')!, 'Search the web').click());
    assert.deepEqual(searches, [{report: reportId, offer: 'offer', version: 1}]);
    assert.match(host.textContent!, /Live web leads/);
    assert.match(host.textContent!, /Understood as/);
    assert.ok(button(host, 'Undo'));
  });
  store.dispose();
});

for (const theme of ['light', 'dark']) {
  test(`U01/U04/${theme}: run metadata appears with checked focus claim, undo and all offered choices`, () => {
    const store = board();
    const html = renderToStaticMarkup(<div data-theme={theme}><Dock store={store} displayFor={() => display}/></div>);
    assert.match(html, /Understood as/); assert.match(html, /Rail passengers, Hungary and Austria/);
    assert.ok(html.includes('hungurary')); assert.ok(html.includes('Undo'));
    assert.match(html, /High-speed breakdown is not held/);
    assert.match(html, /All reporting countries with a published value/);
    for (const label of ['EU members only', 'Compare 2010 to 2014 instead', 'Top 10 only']) assert.ok(html.includes(label));
    assert.match(html, /<strong>Austria: <button[^>]*>17.250<\/button><\/strong>/);
    assert.ok(!html.includes('<strong>Other checked claim'));
    assert.ok(!html.includes('Unsafe')); store.dispose();
  });

  test(`U02/U10/U11/${theme}: chips send references once with a report-wide pending lock; bound values still open`, async () => {
    const store = board();
    const sent: unknown[] = [], opened: unknown[] = [];
    let finish!: () => void;
    await mounted(async (host, render) => {
      await render(<div data-theme={theme}><Dock store={store} displayFor={() => display}
        onApplyAskPatch={async req => {sent.push(req); await new Promise<void>(r => {finish = r;});}}
        onBoundValue={segment => opened.push(segment)}/></div>);
      await act(async () => {button(host, 'EU members only').click(); button(host, 'Top 10 only').click();});
      assert.deepEqual(sent, [{reportId, action}]);
      assert.ok(button(host, 'Undo').disabled);
      assert.ok(host.querySelector('[role="status"]')?.textContent);
      await act(async () => finish());
      await act(async () => button(host, '17.250').click());
      assert.equal(opened.length, 1); assert.equal(store.getState().parts[`${runId}:a:${runId}`].type, 'data-answer');
    }); store.dispose();
  });
}

test('U03/U16: undo can lead to a typed question; stale choice is not selected until accepted', async () => {
  const store = board(); const sent: unknown[] = [];
  store.getState().applyPart({type: 'data-question', id: 'q:recover', data: question} as never, 'undo-run');
  let fail = true;
  await mounted(async (host, render) => {
    await render(<Dock store={store} onApplyAskPatch={async req => {sent.push(req); if (fail) throw new Error('This answer has changed.');}}/>);
    const options = () => host.querySelector<HTMLElement>('.question-card')!;
    await act(async () => button(options(), 'EU members only').click());
    assert.equal(store.getState().choices[question.questionId], undefined);
    assert.match(host.textContent!, /This answer has changed\./);
    fail = false;
    await act(async () => button(options(), 'EU members only').click());
    assert.equal(store.getState().choices[question.questionId], 'eu');
    assert.equal(host.querySelectorAll('.answer-card').length, 1);
    assert.deepEqual(sent, [{reportId, action}, {reportId, action}]);
  }); store.dispose();
});

test('U05: legacy question keeps answer_to and records the choice after admission', async () => {
  const store = board(); const sent: unknown[] = [];
  const {kind: _, ...legacy} = question;
  store.getState().applyPart({type: 'data-question', id: 'q:legacy', data: {...legacy, options: [{id: 'one', label: 'Line', consequence: ''}, {id: 'two', label: 'Bar', consequence: ''}]}} as never, 'edit-run');
  await mounted(async (host, render) => {
    await render(<Dock store={store} onAnswer={req => {sent.push(req);}}/>);
    await act(async () => button(host, 'Line').click());
    assert.deepEqual(sent, [{answerTo: {questionId: question.questionId, choiceId: 'one'}}]);
    assert.equal(store.getState().choices[question.questionId], 'one');
  }); store.dispose();
});

test('one checked clarification option shows its explanation and sends the same report action', async () => {
  const store=board(),sent:unknown[]=[];
  const single={...question,options:question.options.slice(0,1),explanations:['A compatible denominator is unavailable for this normalization.']};
  store.getState().applyPart({type:'data-question',id:'q:one',data:single},'question-run');
  await mounted(async(host,render)=>{
    await render(<Dock store={store} onApplyAskPatch={async request=>{sent.push(request);}}/>);
    const card=host.querySelector<HTMLElement>('.question-card')!;
    assert.match(card.textContent!,/compatible denominator/);
    assert.equal(card.querySelectorAll('.ask-action').length,1);
    await act(async()=>button(card,'EU members only').click());
    assert.deepEqual(sent,[{reportId,action}]);
    assert.equal(store.getState().choices[question.questionId],single.options[0].id);
  });
  store.dispose();
});

test('U08/U09/U21: empty offers and legacy suggestions cannot dispatch; untrusted labels remain text', async () => {
  const store = createBoardStore({reportId});
  for (const part of parts()) {
    if (part.type === 'data-suggestions') part.data = {kind: 'ask_patch', items: [{...alternative, label: '<img src=x onerror=alert(1)>', action: null}]} as never;
    store.getState().applyPart(part, runId);
  }
  const calls: unknown[] = [];
  await mounted(async (host, render) => {
    await render(<Dock store={store} onApplyAskPatch={req => {calls.push(req);}}/>);
    const malformed = button(host, '<img'); assert.equal(malformed.disabled, true); assert.equal(host.querySelector('img'), null);
    await act(async () => malformed.click()); assert.deepEqual(calls, []);
  }); store.dispose();
});

test('U10/U17/U18/U19/U20: replay deduplicates controls; partial data and provider/tool failure stay visible', () => {
  const store = board();
  for (const part of parts()) store.getState().applyPart(part, runId);
  store.getState().applyPart({type: 'data-coverage', id: 'gap', data: {gaps: [{subject: 'Hungary 2015', needed: 'Not published'}]}} as never, runId);
  for (const [i, message] of ['Analysis model unavailable.', 'No model result.', 'Wrong tool returned.'].entries()) {
    store.getState().applyPart({type: 'data-error', id: `err:${i}`, data: {message, traceRef: 'test'}} as never, `failed-${i}`);
    store.getState().applyPart({type: 'data-run', id: `r:${i}`, data: {status: 'failed'}} as never, `failed-${i}`);
  }
  const html = renderToStaticMarkup(<Dock store={store}/>);
  assert.equal((html.match(/Top 10 only/g) ?? []).length, 1);
  for (const text of ['Hungary 2015', 'Not published', 'Analysis model unavailable.', 'No model result.', 'Wrong tool returned.']) assert.ok(html.includes(text));
  assert.equal((html.match(/class="answer-card"/g) ?? []).length, 1); store.dispose();
});

async function withService(handler: typeof fetch, run: (services: ReturnType<typeof createServices>) => Promise<void>) {
  const old = globalThis.fetch; globalThis.fetch = handler;
  try {const services = createServices(() => {}); await services.loadReport(reportId); await run(services);}
  finally {globalThis.fetch = old;}
}
test('U02/U13: action POST is closed and retries ambiguous failure with the same request id', async () => {
  const posts: any[] = [];
  await withService(async (url, init) => {
    if (String(url).startsWith('/api/reports/')) return Response.json(snapshot());
    assert.equal(url, '/api/chat'); posts.push(JSON.parse(String(init?.body)));
    if (posts.length === 1) throw new TypeError('Network response lost');
    return new Response('', {headers: {'x-run-id': 'patched-run'}});
  }, async services => {
    assert.equal(typeof services.onApplyAskPatch, 'function');
    await assert.rejects(async () => {await services.onApplyAskPatch!({reportId, action});}, /Network response lost/);
    await services.onApplyAskPatch!({reportId, action});
  });
  assert.equal(posts.length, 2); assert.deepEqual(posts[0], posts[1]);
  assert.deepEqual(posts[1], {conversation_id: conversationId, report_id: reportId, client_request_id: posts[0].client_request_id,
    message: null, selection: [], answer_to: null, action: wireAction});
});

test('U05: reopened action Retry uses snapshot action; text Retry preserves legacy answer_to', async () => {
  const posts: any[] = [];
  const data = {...snapshot(), user_messages: [
    {id: 'u1', text: 'EU members only', run_id: 'failed-chip', action: wireAction, answer_to: null},
    {id: 'u2', text: 'line', run_id: 'failed-edit', action: null, answer_to: 'edit-question'},
  ]};
  await withService(async (url, init) => {
    if (String(url).startsWith('/api/reports/')) return Response.json(data);
    posts.push(JSON.parse(String(init?.body))); return new Response('', {headers: {'x-run-id': `retry-${posts.length}`}});
  }, async services => {await services.onRetry!('failed-chip', reportId); await services.onRetry!('failed-edit', reportId);});
  assert.deepEqual(posts[0].action, wireAction); assert.equal(posts[0].message, null);
  assert.equal(posts[1].message.text, 'line'); assert.equal(posts[1].answer_to, 'edit-question');
});

test('U05: a historical snapshot without original input metadata cannot retry a display label as text', async () => {
  const posts: unknown[] = [];
  const data = {...snapshot(), user_messages: [{id: 'legacy-action-message', text: 'EU members only', run_id: 'unknown-input'}]};
  await withService(async (url, init) => {
    if (String(url).startsWith('/api/reports/')) return Response.json(data);
    posts.push(init?.body); return new Response('', {headers: {'x-run-id': 'wrong-text-run'}});
  }, async services => {await assert.rejects(services.onRetry!('unknown-input', reportId), /cannot be retried/);});
  assert.deepEqual(posts, []);
});

for (const [status, code, message] of [[409, 'STALE_VERSION', 'This answer has changed.'], [403, 'UNAVAILABLE', 'This action is not available to you.'],
  [413, 'INVALID_ARGUMENT', 'The request is too large.'], [504, 'TIMEOUT', 'Please retry this action.']] as const) {
  test(`U14/U15/U16: ${code} admission preserves server message`, async () => {
    await withService(async url => String(url).startsWith('/api/reports/') ? Response.json(snapshot())
      : Response.json({error: {code, message, retryable: status === 504}}, {status}), async services => {
      assert.equal(typeof services.onApplyAskPatch, 'function');
      await assert.rejects(async () => {await services.onApplyAskPatch!({reportId, action});}, error => error instanceof Error && error.message === message);
    });
  });
}

test('U11: service itself locks concurrent action submissions in one report', async () => {
  let posts = 0, finish!: () => void;
  await withService(async url => {
    if (String(url).startsWith('/api/reports/')) return Response.json(snapshot());
    posts++; await new Promise<void>(r => {finish = r;}); return new Response('', {headers: {'x-run-id': 'one'}});
  }, async services => {
    assert.equal(typeof services.onApplyAskPatch, 'function');
    const first = services.onApplyAskPatch!({reportId, action});
    await assert.rejects(async () => {await services.onApplyAskPatch!({reportId, action: {...action, patchRef: '00000000-0000-4000-8000-000000000078'}});}, /progress|pending|wait/i);
    assert.equal(posts, 1); finish(); await first;
  });
});

test('U09: malformed references never reach admission even outside a component', async () => {
  let posts = 0;
  await withService(async url => {
    if (String(url).startsWith('/api/reports/')) return Response.json(snapshot());
    posts++; return new Response('', {headers: {'x-run-id': 'bad'}});
  }, async services => {
    for (const bad of [null, {...action, patchRef: ''}, {...action, storedAskRef: {...action.storedAskRef, version: 0}},
      {...action, storedAskRef: {...action.storedAskRef, version: 1.5}}, {...action, label: 'Injected text'}, {...action, patch: {geos: ['AT']}}]) {
      await assert.rejects(Promise.resolve().then(() => services.onApplyAskPatch!({reportId, action: bad as never})), /unavailable/);
    }
  }); assert.equal(posts, 0);
});

test('U09: an admission missing its run id cancels the unconsumed response stream', async () => {
  let cancelled = false;
  await withService(async url => {
    if (String(url).startsWith('/api/reports/')) return Response.json(snapshot());
    return new Response(new ReadableStream({cancel() {cancelled = true;}}));
  }, async services => {await assert.rejects(async () => {await services.onApplyAskPatch!({reportId, action});}, /Missing run/);});
  assert.equal(cancelled, true);
});

test('U08/U09: empty metadata and historical string suggestions render no action group or invented value', () => {
  const store = createBoardStore({reportId});
  const empty = parts().filter(part => !['data-understood', 'data-corrections', 'data-assumptions', 'data-suggestions'].includes(part.type));
  for (const part of empty) store.getState().applyPart(part, runId);
  store.getState().applyPart({type: 'data-suggestions', id: 'sg:legacy', data: {items: [{id: 'old', label: 'Old text', action: 'Old text'}]}} as never, runId);
  const html = renderToStaticMarkup(<Dock store={store}/>);
  assert.ok(!html.includes('Suggested alternatives')); assert.ok(!html.includes('Assumptions')); assert.ok(!html.includes('Corrections'));
  assert.ok(!html.includes('999')); assert.match(html, /Claim unavailable/); store.dispose();
});

test('U12: Stop posts cancellation; replayed terminal and late progress cannot restart the turn', async () => {
  const store = board(); const requests: unknown[] = [];
  await withService(async (url, init) => {
    if (String(url).startsWith('/api/reports/')) return Response.json(snapshot());
    requests.push([url, init?.method, JSON.parse(String(init?.body))]); return Response.json({});
  }, async services => {await services.onStop!('chip-run');});
  assert.deepEqual(requests, [['/api/runs/chip-run/cancel', 'POST', {}]]);
  const events = [
    {type: 'data-run', id: 'r:chip', data: {status: 'cancelled'}},
    {type: 'data-progress', id: 'p:late', data: {label: 'Late progress', status: 'running', elapsedMs: 1, slotId: null}},
  ];
  const sse = events.map((part, i) => `id: ${i + 1}\ndata: ${JSON.stringify(part)}\n\n`).join('');
  await readStream(new Response(sse), 0, async (part, seq) => store.getState().applyPart({...part, seq}, 'chip-run'));
  assert.equal(store.getState().activeRuns['chip-run'], false);
  const html = renderToStaticMarkup(<Dock store={store}/>);
  assert.match(html, /Stopped/); assert.equal((html.match(/class="answer-card"/g) ?? []).length, 1);
  store.dispose();
});

test('U10: repeated admitted run id retains stream cursor and server-resolved user message only once', async () => {
  const data = {...snapshot(), user_messages: [{id: 'server-message', text: 'Server resolved alternative', run_id: 'accepted', action: wireAction, answer_to: null}], cursors: {...snapshot().cursors, accepted: 8}};
  const received: unknown[] = [], eventURLs: string[] = [];
  await withService(async (url, init) => {
    if (String(url).startsWith('/api/reports/')) return Response.json(data);
    if (String(url).startsWith('/api/runs/')) {eventURLs.push(String(url)); return new Response('');}
    assert.equal(JSON.parse(String(init?.body)).message, null);
    return new Response('', {headers: {'x-run-id': 'accepted'}});
  }, async services => {
    const stop = services.subscribe!(reportId, () => {}, message => received.push(message));
    try {await services.onApplyAskPatch!({reportId, action}); await services.onApplyAskPatch!({reportId, action});}
    finally {stop();}
  });
  assert.deepEqual(eventURLs, [], 'admission replay must not open a second completed stream');
  assert.equal(received.length, 0, 'existing message must not be delivered a second time');
});

test('U16: Retry on a failed chip turn renders the server error instead of an unhandled rejection', async () => {
  const store = board();
  store.getState().applyPart({type: 'data-run', id: 'r:failed', data: {status: 'failed', finishReason:'MODEL_UNAVAILABLE',
    widgetIds:[],latencyMs:1,firstWidgetMs:null,spendMicros:null,budget:'settled'}}, 'failed-chip');
  await mounted(async (host, render) => {
    await render(<Dock store={store} onRetry={async () => {throw new Error('This answer has changed.');}}/>);
    await act(async () => button(host, 'Retry').click());
    assert.match(host.querySelector('[role="alert"]')?.textContent ?? '', /This answer has changed\./);
  }); store.dispose();
});
