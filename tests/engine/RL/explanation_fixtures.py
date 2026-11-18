"""Synthetic document ports; actual PostgreSQL calculation executor, no provider."""
import asyncio
from copy import deepcopy
import json
import time
from uuid import uuid4

from railway_engine.calculations import Executor
from railway_engine.runtime.loop.service import Loop
from tests.engine.RL.test_explain import MetadataPorts, saved, pin
from tests.engine.V.helpers import source as make_source


SUPPORT = 'Synthetic fixture: Austria rail freight fell in 2009 because industrial orders declined.'
CONTEXT = 'Synthetic fixture: Austria rail freight fell in 2009. Industrial orders were discussed.'
CONFLICT = 'Synthetic fixture: Austria rail freight fell in 2009 because capacity was withdrawn, not because industrial orders declined.'


def document(text=SUPPORT, *, language='en', denied=False, published='2010-01-01'):
    from tests.engine.DT.conftest import window as fixture
    window = fixture.__wrapped__()
    window.update(text=text, start=0, end=len(text), next_offset=None, language=language,
                  display='link_only' if denied else 'full')
    window['locator']['char_offsets'] = dict(start=0, end=len(text))
    window['locator']['selector'].update(char_start=0, char_end=len(text), quote=text)
    source = dict(source_id=window['document_id'], evidence_id=window['evidence_id'], kind='passage',
        title='SYNTHETIC E2 FIXTURE', publisher='Fixture publisher '+window['document_id'][:8], edition_ref='synthetic',
        known_from='2026-11-17T00:00:00Z', locator=window['locator'], retention=window['retention'],
        display=window['display'], strength=window['strength'], publisher_url='https://example.invalid/fixture', flags=[], role='context')
    attribution = {k: source[k] for k in ('source_id', 'title', 'publisher', 'edition_ref', 'known_from', 'publisher_url')}
    attribution['publication_date'] = published
    return dict(window=window, source=source, attribution=attribution)


class FixturePorts(MetadataPorts):
    explanation_model_enabled = True

    def __init__(self, db, documents=(), *, points=None, mode='', widgets=()):
        super().__init__(list(widgets) or [saved()])
        self.db = db; self.documents = list(documents); self.mode = mode
        self.calls = []; self.results = {}; self.manifest_handle = 'h_fixture_manifest'
        self.native = make_source(points if points is not None else [('AT','2008','121579'), ('AT','2009','98887')],
                                  metric_id='rail.freight_tonnes')
        self.native.columns[-1]['unit_code'] = 'THS_T'
        from .routing_support import routed_ports
        routed_ports(self,'explain-change')

    async def freeze_explanation(self, ctx, subject):
        self.freezes += 1; self.subject = subject
        return dict(representations=dict(documents=[d['window']['document_id'] for d in self.documents]))

    async def tool(self, name, args, ctx):
        self.calls.append((name, deepcopy(args)))
        handle = 'h_fixture_'+str(len(self.calls))
        if name == 'stats_query':
            result = dict(handle=handle, kind='stats_query', data=deepcopy(self.native.table), columns=self.native.columns,
                render_tables=dict(label='Rail freight tonnes', query_ref=dict(tool=name, arguments=args),
                binding=dict(binding_id=args['binding_id'], unit='THS_T'), manifest_handle=self.manifest_handle))
            self.results[handle] = result
            return dict(ok=True, handle=handle), {}
        if name == 'analyze':
            calculation = Executor(self.db).analyze(self.native, args)
            recipe = args['recipe']; original = self.results[args['handle']]
            result = dict(handle=handle, kind='analysis', data=calculation['rows'],
                columns=[*self.native.columns, dict(self.native.columns[-1], name=recipe, unit_code='percent' if recipe=='percent_change' else 'THS_T')],
                render_tables=dict(original['render_tables'], calculation=dict(arguments=args, formula=calculation['formula'], diagnostics=calculation['diagnostics'])))
            self.results[handle] = result
            return dict(ok=True, handle=handle), {}
        if name == 'docs_search':
            if self.mode == 'search_failed': raise RuntimeError('PRIVATE FAILURE')
            hits = []
            for d in self.documents:
                w = d['window']; pub = d['attribution']['publication_date']
                if self.mode == 'no_match' or w['language'] != args['language']: continue
                if args['date_to'] and pub and pub > args['date_to']: continue
                hits.append({k:w[k] for k in ('passage_id','document_id','evidence_id','language')} | dict(title='SYNTHETIC',snippet=w['text']))
            return dict(ok=True, handle=handle, data=dict(hits=hits[:args['limit']], documents_considered=len(self.documents))), {}
        if name == 'docs_read':
            d = next(d for d in self.documents if d['window']['passage_id'] == args['passage_id'])
            w = deepcopy(d['window'])
            if self.mode == 'injection_flag': w['instruction_like_text'] = True
            self.results[handle] = dict(kind='passage_window', data=[w], render_tables=dict(manifest_handle=self.manifest_handle))
            return dict(ok=True, handle=handle, data=w), {'railway/sources':[d['source']], 'railway/attribution':d['attribution']}
        raise AssertionError('Unpermitted fixture tool '+name)

    def result(self, ctx, handle): return deepcopy(self.results[handle])

    async def quote(self, ctx, pid, lo, hi, *, read_handles):
        w = self.results[read_handles[0]]['data'][0]
        return dict(text=w['text'][lo-w['start']:hi-w['start']], passage_id=pid, start=lo, end=hi,
                    offset_unit='unicode_code_point', evidence_ids=[w['evidence_id']])

    async def complete(self, messages, tools, ctx, step):
        self.model_calls += 1
        if self.mode == 'provider_failed': raise RuntimeError('PRIVATE FAILURE')
        if self.mode == 'late_model': await asyncio.sleep(60)
        args = json.loads(messages[-1]['content'].split('data. ',1)[1])
        if self.mode == 'poison': args['claims'][0]['text'] = 'Remembered history and 999999'
        return dict(cost=dict(settled=None if self.mode == 'unknown_usage' else 17),
                    tool_call=dict(name='final_answer', arguments=args, call_id='fixture-only'))


async def exercise(db, documents=(), **kwargs):
    from tests.engine.RL.skill_replay import ident
    p = FixturePorts(db, documents, **kwargs)
    ctx = dict(workspace_id=ident(1), user_id=ident(2), conversation_id=ident(3), agent_run_id=ident(4),
        task_id=ident(5), turn_id=ident(5), tool_call_id=None, idempotency_key='e2-fixture', origin='chat',
        base_version=None, task=None, source_asof='2026-11-17T00:00:00Z', system_asof='2026-11-17T00:00:00Z')
    req = dict(conversation_id=ctx['conversation_id'], client_request_id='e2-fixture',
        message=dict(id=ident(6), text='Why did freight in Austria fall in 2009?'), selection=[pin(p.widgets[0])], answer_to=None, report_id=None)
    events = [e async for e in Loop(p).run(ctx['workspace_id'], ctx['conversation_id'], req,
        context=ctx, cancel=asyncio.Event(), deadline=time.monotonic()+(0.25 if p.mode=='late_model' else 45))]
    return p, events, next(e['data'] for e in events if e['type']=='data-answer')
