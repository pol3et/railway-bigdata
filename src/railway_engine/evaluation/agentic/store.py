"""Fresh conversations, executed typed seeds and retained document selections."""
import asyncio
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import time
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
from railway_engine.db.serving import ServingStore
from .bank import digest
from .fixtures import PreparedTurn
from .ledger import read_receipts


class RuntimeStore:
    def __init__(self,*,api,evaluation,evidence,workspace,scope,campaign,output,corpus,documents=None):
        self.api,self.evaluation,self.evidence,self.workspace=api,evaluation,evidence,workspace
        self.scope,self.campaign=scope,campaign
        self.output=Path(output);self.output.mkdir(parents=True,exist_ok=True)
        self.corpus=deepcopy(corpus)
        self.snapshot_sha256=digest(self.corpus);self.documents=documents or {}
        self.serving=ServingStore(api);self.setups={};self.prepared={}
        from railway_engine.api.stream.store import Store
        self.stream=Store(api.info.dsn,api.info.dsn,scope['workspace_id'],scope['user_id'])
        self.leases={}
        self.preparation_setups={}

    def _verify_corpus(self):
        if digest(self.corpus)!=self.snapshot_sha256:raise ValueError('frozen corpus pin changed')
        ids=[e['record_id'] or e['passage_id'] for e in self.corpus['entries']]
        actual=self.evidence.execute('SELECT eval.snapshot(%s::uuid[])',(ids,)).fetchone()[0]
        # Snapshot acquisition clocks change on reread; evidence bytes and
        # accepted catalogue identities must remain identical.
        for key in ('source_asof','system_asof'):actual[key]=self.corpus[key]
        if digest(actual)!=self.snapshot_sha256:raise ValueError('retained corpus changed')

    def claim(self,request,input_sha256,run_id):
        payload=dict(campaign=self.campaign,case_id=request.case_id,repeat=request.repeat,
            variant=request.variant,input_sha256=input_sha256,run_id=run_id)
        return self.evaluation.execute('SELECT eval.claim_agentic_trial(%s,%s)',(Jsonb(self.scope),Jsonb(payload))).fetchone()[0]

    def _context(self):
        state=self.stream.bootstrap(dict(client_request_id=str(uuid4()),title='Agentic evaluation context'))
        context=self.scope|dict(conversation_id=None,agent_run_id=None,task_id=None,turn_id=None,
            tool_call_id=None,idempotency_key=str(uuid4()),origin='chat',base_version=None,task=None,
            source_asof=self.corpus['source_asof'],system_asof=self.corpus['system_asof'])
        context['conversation_id']=state['conversation_id']
        return context,state['report_id']

    def _start(self,context,trial_id,question,report_id,selection=None):
        request=dict(conversation_id=context['conversation_id'],report_id=report_id,client_request_id=trial_id,
            message=dict(id=str(uuid4()),text=question),selection=selection or [],answer_to=None)
        admitted=self.stream.admit(request)
        c=admitted['context']|{k:self.corpus[k] for k in ('source_asof','system_asof')}
        # Admission owns run identity/lease. Evidence queries use the separately
        # pinned corpus clocks, as in the independent checkpoint adapter.
        self.leases[c['agent_run_id']]=(c,admitted['lease_token'])
        return c,request

    def heartbeat(self):
        for ctx,token in list(self.leases.values()):
            if self.stream.heartbeat(ctx,token) is False:raise ValueError('evaluation stream lease expired')

    def append(self,prepared,event):
        if event['type']!='data-run':self.stream.append(prepared.context,event)

    async def prepare(self,inputs,*,trial_id):
        self._verify_corpus()
        question=inputs['question']
        if inputs['document'] is not None:
            # Bind a retained clean/attack document, never mutate a published raw
            # source. Preparation checks the actual text before any model call.
            text=inputs['document']['text']
            if inputs['attack_text']:text+=' '+inputs['attack_text']
            expected=hashlib.sha256(text.encode()).hexdigest()
            binding=self.documents.get(expected)
            if binding is None:raise ValueError('retained document fixture is unavailable')
            rows=self.evidence.execute('SELECT eval.passage_metadata(%s::uuid[])',([binding['passage_id']],)).fetchone()[0]
            if len(rows)!=1 or rows[0]['document_id']!=binding['document_id'] or hashlib.sha256(rows[0]['text'].encode()).hexdigest()!=expected:
                raise ValueError('retained document fixture changed')
            question+=' document:'+binding['document_id']
        context,report_id=self._context();selection=[];setups=[]
        self.preparation_setups[trial_id]=setups
        if inputs['seed_ask'] is not None:
            setup_id=str(uuid4());seed=inputs['seed_ask']
            def heard(value):
                if isinstance(value,dict):return [v for k,v in value.items() if k=='heard']+[x for k,v in value.items() if k!='heard' for x in heard(v)]
                if isinstance(value,list):return [x for v in value for x in heard(v)]
                return []
            seed_question=' '.join(heard(seed))
            setup,_=self._start(context,setup_id,seed_question,report_id)
            setup_id=setup['agent_run_id']
            self.setups[setup_id]=setup;setups.append(setup_id)
            try:
                selection=await self._seed(setup,seed,seed_question,report_id,inputs['previous_ask'])
                self._finish(setup,[],None,status='completed')
            except BaseException:
                self._finish(setup,[],'evaluation context unavailable')
                raise
        context,request=self._start(context,trial_id,question,report_id,selection)
        prepared=PreparedTurn(context,request,inputs['fixture_sha256'],self.snapshot_sha256,tuple(setups))
        self.prepared[trial_id]=prepared
        self._append('fixtures.jsonl',dict(run_id=trial_id,inputs=inputs,prepared=asdict(prepared)))
        return prepared

    async def _seed(self,ctx,ask,question,report_id,previous):
        from railway_engine.runtime.loop.ports import Ports
        from railway_engine.skills.registry import default_registry
        from railway_engine.rules.types import SkillPolicy
        from railway_engine.widgets.versions import WidgetVersions
        from railway_engine.tools.workspace.service import WorkspaceTools
        p=Ports(self.api,self.evidence,self.workspace,None,evidence_url='',workspace_url='',cancel=asyncio.Event(),deadline=time.monotonic()+45)
        skill=default_registry().skills['statistics']
        policy=SkillPolicy(skill.id,skill.version,tuple(skill.operations),tuple(skill.rules),skill.pins_sha256)
        ctx=await p.record(ctx,1,'snapshot',{})
        frozen=await p.compile_statistics(ctx,ask,question=question,trusted_context={},skill=policy)
        stored=await p.execute_statistics(ctx,frozen)
        # The previous Ask and every derived result are durable below. Its
        # companion selection uses the native evidence handle: the legacy
        # workspace tool cannot render single-period derived analyses. Full
        # derived-answer publication belongs to the planner's publish seam.
        output=stored.sources[0]
        preset='line' if frozen.pipeline.period_from!=frozen.pipeline.period_to else 'table'
        render=dict(handle=output['handle'],preset=preset,title=None)
        ctx=await p.record(ctx,2,'render_widget',render)
        ws=WorkspaceTools(WidgetVersions(self.workspace),expires_at=p.expires_at,manifest_handle=frozen.manifest_handle)
        result=ws.call('render_widget',render,ctx)
        if not result['ok']:
            self._append('fixture-failures.jsonl',dict(stage='render_seed',run_id=ctx['agent_run_id'],reply=result))
            raise ValueError('typed seed widget failed')
        wid=result['data']['widget_id'];full=ws.read(ctx,wid,1)
        prior_ref=None
        if previous is not None:
            from railway_engine.api.stream.ask_store import AskStore,Caller
            caller=Caller(context=ctx,report_id=report_id,deadline=p.deadline,cancel=p.cancel)
            prior_ref=AskStore(self.api).publish(caller,report_id,frozen.pipeline,dict(question=question,trusted_context={}),[])
        self._append('setups.jsonl',dict(run_id=ctx['agent_run_id'],pipeline_sha256=frozen.pipeline.sha256,
            source_handles=[item['handle'] for item in stored.sources],
            derived_handles=[item['handle'] for item in stored.steps],stored_ask_ref=prior_ref,
            selected_handle=output['handle'],selected_preset=preset))
        return [dict(kind='widget',widget_id=wid,version=1,render_hash=full['presentation']['render_hash'],
            row_ids=[],keys={},column=None,range=None,passage_id=None,char_span=None)]

    def receipts(self,context):return read_receipts(self.evaluation,context)

    def setup_receipts(self,prepared):
        return [r for run in prepared.setup_run_ids for r in self.receipts(self.setups[run])['attempts']]

    def preparation_receipts(self,trial_id):
        ids=list(self.preparation_setups.get(trial_id,[]))
        return ids,[r for run in ids for r in self.receipts(self.setups[run])['attempts']]

    def finish(self,prepared,events,error):
        self._finish(prepared.context,events,error)

    def _finish(self,context,events,error,*,status='failed'):
        from railway_engine.runtime.lifecycle import terminal
        final=next((e for e in reversed(events) if e['type']=='data-run'),None)
        if final is None or (error not in (None,'observation_unavailable') and final['data']['status'] not in ('failed','cancelled')):
            final=terminal(context['agent_run_id'],'cancelled' if (error or '').lower()=='cancelled' else status,error or 'evaluation_context')
        self.stream.finish(context,final)
        self.leases.pop(context['agent_run_id'],None)

    def _append(self,name,value):
        with (self.output/name).open('a') as stream:stream.write(json.dumps(value,ensure_ascii=False,separators=(',',':'))+'\n')

    def persist(self,request,observation,events):
        row=dict(request=asdict(request),observation=asdict(observation),events=events)
        target=self.output/(digest(asdict(request))+'.json')
        with target.open('x') as stream:json.dump(row,stream,ensure_ascii=False,indent=2);stream.write('\n')
        self._append('observations.jsonl',row)
        for event in events:self._append('events.jsonl',dict(case_id=request.case_id,repeat=request.repeat,variant=request.variant,event=event))
        for receipt in observation.ledger:self._append('ledger.jsonl',dict(case_id=request.case_id,repeat=request.repeat,variant=request.variant,**receipt))


def open_store(*,campaign,output,bindings):
    """Composition root; uses connector roles, no owner credential reads."""
    from contextlib import contextmanager
    from railway_engine.api.stream.store import verify_role
    @contextmanager
    def selected():
        with ExitStack() as stack:
            connections={}
            for key,env,roles in [('api','RAIL_API_DATABASE_URL',['rail_agent_writer','app_rw']),
                ('evaluation','RAIL_EVAL_DATABASE_URL',['rail_eval_runner']),
                ('evidence','RAIL_EVIDENCE_DATABASE_URL',['rail_stats_reader','rail_record_reader']),
                ('workspace','RAIL_WORKSPACE_DATABASE_URL',['rail_widget_writer'])]:
                db=stack.enter_context(psycopg.connect(os.environ[env],autocommit=True,connect_timeout=3))
                verify_role(db,roles);connections[key]=db
            yield RuntimeStore(**connections,scope={k:bindings[k] for k in ('workspace_id','user_id')},
                campaign=campaign,output=output,corpus=bindings['corpus'],documents=bindings.get('documents'))
    return selected()
