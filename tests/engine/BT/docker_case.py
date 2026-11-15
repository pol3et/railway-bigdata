"""Real HTTP/SQL/publisher-data chain; only model transport is scripted."""
import asyncio
import hashlib
from io import BytesIO
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from railway_engine.calculations.contracts import validator
from railway_engine.db.serving import ServingStore
from railway_engine.models import Gateway
from railway_engine.runtime.loop import ports
from railway_engine.runtime.loop.host import ask
from tests.engine.RL import docker_case as base
from tests.engine.RL.support import Scripted
from tests.engine.BT.fixtures import QUESTION

OUT = Path('/evidence')


class Model(Scripted):
    def __init__(self, case):
        super().__init__()
        self.case = case

    def complete(self, *a, **kw):
        reply = super().complete(*a, **kw)
        name, args = reply['tool_call']['name'], reply['tool_call']['arguments']
        if self.case != 'exact':
            if name == 'stats_query': args['period_to'] = '2023'
            if name == 'analyze': args['to_period'] = '2023'
        mutations = {
            'period': ('stats_query', {'period_to': '2014'}),
            'start': ('stats_query', {'period_from': '2011'}),
            'country': ('stats_query', {'geo': ['HU']}),
            'metric': ('stats_query', {'metric_id': 'rail.passengers'}),
            'frequency': ('stats_query', {'frequency': 'Q', 'period_from': '2010-Q1', 'period_to': '2023-Q4'}),
            'publisher': ('stats_query', {'binding_id': 'ksh.sza0016.mio_pkm'}),
            'recipe': ('analyze', {'recipe': 'percent_change'}),
            'analysis-period': ('analyze', {'to_period': '2014'}),
        }
        if self.case in mutations and name == mutations[self.case][0]: args.update(mutations[self.case][1])
        return reply


class Transport:
    def __init__(self, case): self.model = Model(case)
    def __call__(self, profile, payload, **bounds):
        history = [dict(role='tool',content=item['output']) for item in payload['input'] if item.get('type') == 'function_call_output']
        reply = self.model.complete('analyst', history, None, None, None, None, None)
        return reply | dict(output=None, usage={'input':1,'output':1,'cached':0,'cache_write':0,'reasoning':0},provider_request_id='scripted-BT',ttft=None)


def export(case, data, replay=None):
    with base.admin() as db, db.cursor(row_factory=dict_row) as cur:
        calls = cur.execute('SELECT seq,tool_name,args FROM conv.tool_call WHERE agent_run_id=%s ORDER BY seq',(data['run_id'],)).fetchall()
        scope = next(r['args'] for r in calls if r['tool_name'] == 'request_scope')
        results = cur.execute("SELECT handle,kind,output,render_tables FROM serve.derived_result WHERE agent_run_id=%s AND render_tables ? 'query_ref' ORDER BY executed_at",(data['run_id'],)).fetchall()
        versions = cur.execute('SELECT count(*) AS n FROM serve.widget_version WHERE agent_run_id=%s',(data['run_id'],)).fetchone()['n']
    captures = {c['evidence_id']: {k:c[k] for k in ('artifact_sha','evidence_id','record_id','selector','requested_uri')}
                for result in results for c in result['render_tables'].get('captures',[])}
    from railway_engine.storage import Storage
    from railway_engine.acquisition.stats.parser import decode_window
    originals = {}
    rows = {r['row_id']: r for result in results if result['kind']=='stats_query' for r in result['output']}
    for capture in captures.values():
        sha=capture['artifact_sha']
        if sha not in originals:
            content=(Path(os.environ['RAIL_RAW_ROOT'])/Storage.key(sha)).read_bytes()
            assert hashlib.sha256(content).hexdigest()==sha
            originals[sha]=content
        window=decode_window(BytesIO(originals[sha]),capture['selector'],dict(rows_before=1,rows_after=1,columns=[]))
        value=window['rows'][window['focus']['r']][window['focus']['c']]
        row=rows[capture['record_id']]
        if row['values']['value'] is not None: assert Decimal(value)==Decimal(row['values']['value'])
        capture.update(window=window,hash_verified=True,stored_cell_verified=True)
    proof = dict(case=case, commit=os.environ['RAIL_SMOKE_COMMIT'], proof_mode='live luna-low' if case=='live' else 'scripted generation; real HTTP, SQL, arithmetic and retained publisher captures',
        run_id=data['run_id'], versions=versions, terminal=data['events'][-1]['data'],
        source_hashes=sorted({c['artifact_sha'] for c in captures.values()}),
        results=[dict(handle=r['handle'],kind=r['kind'],rows=r['output'],calculation=r['render_tables'].get('calculation')) for r in results])
    for name, value in [('request-scope',scope),('events',data),('stored-checks',proof),('source-locators',list(captures.values())),('replay',replay or {'requested':False})]:
        (OUT/f'{case}-{name}.json').write_text(json.dumps(value,indent=2,default=str)+'\n')
        if case=='partial-replay': (OUT/f'{name}.json').write_text(json.dumps(value,indent=2,default=str)+'\n')
    return proof


def live_budget():
    with base.admin() as db, db.cursor(row_factory=dict_row) as cur:
        calls = cur.execute("""SELECT a.request_id,c.model_id,c.status,c.usage_known,c.input_tokens,c.output_tokens,
            a.params->>'reasoning_effort' AS reasoning_effort,
            (SELECT coalesce(sum(s.amount_micro_usd),0) FROM ops.spend_entry s WHERE coalesce(s.model_call_id,s.id)=a.request_id) AS charged_micro_usd
            FROM ops.admin_action a LEFT JOIN ops.model_call c ON c.id=a.request_id
            WHERE a.action='model_attempt_started' AND a.params->>'budget_scope'='b-task-live' ORDER BY a.at""").fetchall()
    record=base.budget_record(calls)
    Path(os.environ['RAIL_LIVE_BUDGET_FILE']).write_text(json.dumps(record,indent=2,default=str)+'\n')
    print(json.dumps({'live_calls':len(calls),'charged_micro_usd':record['charged_micro_usd'],'unresolved':record['unresolved']}),flush=True)


def run(case):
    live = case == 'live'
    if live:
        from tests.engine.BT.smoke import live_gateway_limits
        class LiveGateway(Gateway):
            def __init__(self,*a,**kw):
                kw['budget_limits']=live_gateway_limits(kw['budget_limits'])
                super().__init__(*a,**kw)
        ports.Gateway=LiveGateway
    else:
        base.scripted_qualification()
        class ScriptedGateway(Gateway):
            def __init__(self,*a,**kw):
                super().__init__(*a,**(kw | {'transport':Transport(case)}))
        ports.Gateway = ScriptedGateway
    c = base.context()
    question = QUESTION.replace('2023','2014') if case=='exact' else QUESTION
    client = str(uuid4())
    with psycopg.connect(os.environ['RAIL_API_DATABASE_URL'],autocommit=True) as db:
        data=asyncio.run(ask(db,c,question,client,seconds=45))
        replay=None
        if case=='partial-replay':
            replay=asyncio.run(ask(db,c,question,client))
            assert replay['replayed'] and replay['events']==data['events']
    for event in data['events']: validator('schema/stream.schema.json').validate(event)
    proof=export(case,data,replay)
    terminal=proof['terminal']
    if live: live_budget()
    if case=='exact':
        assert terminal['status']=='completed' and proof['versions']==1,terminal
        answer=next(e['data'] for e in data['events'] if e['type']=='data-answer')
        assert len(answer['claims'])==2 and any('57 MIO_PKM' in c['text'] for c in answer['claims'])
    elif case in ('partial-replay','live'):
        assert terminal['status']=='partial' and terminal['finish_reason']=='PARTIAL_COVERAGE',terminal
        answer=next(e['data'] for e in data['events'] if e['type']=='data-answer')
        assert answer['reason'] is None and len(answer['claims'])==1
        assert answer['claims'][0]['id']=='change-AT'
        assert any('2015–2023' in c['detail'] for c in answer['coverage'])
        sources=[r for r in proof['results'] if r['kind']=='stats_query']
        assert len(sources)==1 and len(sources[0]['rows'])==28 and proof['versions']==1
        assert all('2010 to 2014' not in c['text'] for c in answer['claims'])
    else:
        assert terminal['finish_reason']=='REQUEST_SCOPE_MISMATCH' and proof['versions']==0,terminal
    print(json.dumps({'case':case,'ok':True,**terminal}),flush=True)


if __name__=='__main__':
    case=sys.argv[1]
    if case=='setup': base.setup()
    elif case=='budget': live_budget()
    elif case=='scope-attack':
        for name in ('period','start','country','metric','frequency','publisher','recipe','analysis-period'): run(name)
    else: run(case)
