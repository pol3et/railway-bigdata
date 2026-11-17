"""Opt-in E2 hosted fixture proof. No real historical document claims.

The application gateway alone loads RAIL_HOSTED_ENV_FILE. Never print its
profile/credentials. All provider attempts share the $0.50 ledger scope.
"""
import argparse
import asyncio
import json
import os
from pathlib import Path
import time
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

from infra.containers.test_support import migrated_test_database
from railway_engine.api.stream.store import Store
from railway_engine.models import Gateway, PostgresLedger, load_settings
from railway_engine.models.composition import resolve_profile
from railway_engine.models.qualification import qualify, GatewayProbe
from railway_engine.models.settings import rate_card_from_config
from railway_engine.runtime.loop.host import ModelStorage
from railway_engine.runtime.loop.ports import Ports
from railway_engine.runtime.loop.service import Loop
from tests.engine.RL.test_explanation_storage import HeldPorts, publish_fixture, publish_statistics
from tests.engine.RL.test_explain_saved import request


class HostedPorts(HeldPorts):
    async def complete(self, messages, tools, ctx, step):
        # Called only after E2 has read a supporting fixture passage. Qualify the
        # live transport here, so even probes cannot precede candidate evidence.
        assert any(c['id'].startswith('e2-quote:') for c in json.loads(messages[-1]['content'].split('data. ',1)[1])['claims'])
        if not self.gateway.profile.capabilities.get('named_tool_choice'):
            gateway_probe=GatewayProbe(self.gateway,dict(kind='agent',agent_run_id=ctx['agent_run_id']),deadline=self.deadline-6,max_output_tokens=256)
            self.probe_errors=[]
            def probe(case,payload):
                try: return gateway_probe(case,payload)
                except Exception as exc:
                    self.probe_errors.append(dict(case=case,type=type(exc).__name__,detail=str(exc) if str(exc).startswith(('Private ', 'I/O operation failed:')) else 'Probe failed'))
                    raise
            record=await asyncio.to_thread(qualify,self.gateway.profile,probe,
                cases=['named_tool_choice','forced_final','forced_route','usage_fields'],fail_fast=True)
            self.qualification=record
            if not all(record['outcomes'].get(k) for k in ('named_tool_choice','forced_final','forced_route','usage_fields')):
                raise ValueError('Hosted qualification failed')
            await asyncio.to_thread(self.gateway.install_qualification,record,dict(kind='agent',agent_run_id=ctx['agent_run_id'],step='qualification'),deadline=self.deadline-6)
        self.model_calls += 1
        return await Ports.complete(self,messages,tools,ctx,step)


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--out',type=Path,required=True); parser.add_argument('--diagnose',action='store_true')
    args=parser.parse_args(); args.out.mkdir(parents=True,exist_ok=True)
    spend_file=args.out/'hosted-spend.json'
    if spend_file.exists(): raise SystemExit('A hosted attempt record already exists; do not repeat blindly.')
    marker=Path.home()/'t9/README.md'
    if not marker.is_file(): raise SystemExit('T9 is required for proof artifacts.')
    if os.environ.get('RAIL_HOSTED_ENV_FILE') != '<home>/orca/workspaces/railway-bigdata/main/local.env':
        raise SystemExit('The authorized hosted env-file path is required.')
    root=Path.home()/'t9/<user>/data/RAILWAY/b-explain-e2'/uuid4().hex
    root.mkdir(parents=True); (root/'model').mkdir()
    spend_file.write_text(json.dumps(dict(status='started',cap_micro_usd=500000,fixture=True))+'\n')
    summary=dict(fixture=True,cap_micro_usd=500000,calls=[])
    with migrated_test_database(None,'postgresql://postgres@127.0.0.1:55430/postgres') as dsn:
        with psycopg.connect(dsn,autocommit=True) as db:
            import importlib.util
            spec=importlib.util.spec_from_file_location('fixture_helpers',Path(__file__).resolve().parents[3]/'db/tests/K/helpers.py')
            helpers=importlib.util.module_from_spec(spec); spec.loader.exec_module(helpers)
            (root/'seed').mkdir(); helpers.publish_sources(db,root/'seed')
            from railway_engine.catalogue.reference import accept_reference
            accept_reference(db,**helpers.actor(db))
            publish_statistics(db,root/'stats'); publish_fixture(db,root/'doc')
            actor=helpers.actor(db)
            stream=Store(dsn,dsn,actor['workspace_id'],actor['actor_id'])
            boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='SYNTHETIC E2 hosted proof'))
            req=request(boot,'Why did freight in Austria fall in 2009?')
            context=stream.admit(req)['context']
            profile=resolve_profile(profile_name='hosted')
            if (profile.model_id,profile.reasoning_effort)!=('gpt-6-luna','low'): raise ValueError('Wrong hosted profile')
            rate=rate_card_from_config(profile=profile)
            db.execute('''INSERT INTO ops.rate_card(provider_profile,model_id,version,input_micro_usd_per_million,
                cached_micro_usd_per_million,cache_write_micro_usd_per_million,output_micro_usd_per_million,source_note,valid_from)
                VALUES(%(provider_profile)s,%(model_id)s,%(version)s,%(input_micro_usd_per_million)s,
                %(cached_micro_usd_per_million)s,%(cache_write_micro_usd_per_million)s,%(output_micro_usd_per_million)s,%(source_note)s,%(valid_from)s)''',rate)
            source=str(db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()[0])
            gateway=Gateway(PostgresLedger(dsn),ModelStorage(root/'model',db,mount_marker=marker),load_settings(),profile,
                workspace_id=actor['workspace_id'],source_id=source,budget_limits=dict(budget_scope='b-explain-e2',scope_cap_micro_usd=500000,run_cap_micro_usd=100000))
            if args.diagnose:
                def no_network(*args,**kwargs): raise AssertionError('Diagnostic transport refuses all external calls')
                gateway.transport=no_network
            async def execute():
                ports=HostedPorts(db,db,db,gateway,evidence_url='',workspace_url='',cancel=asyncio.Event(),deadline=time.monotonic()+45)
                events=[e async for e in Loop(ports).run(context['workspace_id'],context['conversation_id'],req,context=context,cancel=ports.cancel,deadline=ports.deadline)]
                return ports,events
            try:
                ports,events=asyncio.run(execute())
                (args.out/'hosted-events.json').write_text(json.dumps(events,indent=2,ensure_ascii=False)+'\n')
                if hasattr(ports,'qualification'):
                    (args.out/'hosted-qualification.json').write_text(json.dumps(ports.qualification,indent=2)+'\n')
                summary['probe_errors']=getattr(ports,'probe_errors',[])
                answer=next(e['data'] for e in events if e['type']=='data-answer')
                summary['answer_coverage']=answer['coverage'][0]['state']
                summary['status']='passed' if answer['coverage'][0]['state']=='covered' else 'fallback'
            except Exception as exc:
                summary.update(status='failed',error_type=type(exc).__name__)
            finally:
                with db.cursor(row_factory=dict_row) as cur:
                    summary['calls']=cur.execute('''SELECT m.id::text,m.role_label,m.model_id,m.status,m.usage_known,
                        m.input_tokens,m.output_tokens,m.prompt_version,
                        (SELECT sum(amount_micro_usd) FROM ops.spend_entry s WHERE s.model_call_id=m.id AND s.kind='settlement') AS settled_micro_usd
                        FROM ops.model_call m WHERE m.agent_run_id=%s ORDER BY m.created_at,m.id''',(context['agent_run_id'],)).fetchall()
                summary['settled_micro_usd']=sum(c['settled_micro_usd'] or 0 for c in summary['calls'])
                summary['reserved_micro_usd']=db.execute("SELECT coalesce(sum(amount_micro_usd),0) FROM ops.spend_entry WHERE agent_run_id=%s AND kind IN ('reservation','release')",(context['agent_run_id'],)).fetchone()[0]
                summary['all_usage_known']=not summary['reserved_micro_usd'] and all(c['usage_known'] for c in summary['calls'])
                summary['artifacts']=str(root)
                spend_file.write_text(json.dumps(summary,indent=2,default=str)+'\n')
    print(json.dumps(summary,default=str))
    return 0 if summary.get('status')=='passed' and summary['all_usage_known'] else 1


if __name__=='__main__': raise SystemExit(main())
